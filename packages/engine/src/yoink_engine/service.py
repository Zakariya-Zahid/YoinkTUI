"""Standalone engine service: one owner for queue execution and history.

``EngineService`` is independent of Textual and of any client UI.  The engine
CLI, local daemon, Python client SDK, and future desktop client all drive
downloads through this service.  Legacy ``yoinktui`` remains a separate
behavior-frozen product in v1.1 and shares storage via the lock in
:mod:`yoink_engine.locks`.
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import platform
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from yoink_engine import __version__
from yoink_engine.config import AppConfig, load_config
from yoink_engine.errors import DownloadError, EngineError, ErrorReason, classify_error
from yoink_engine.hooks import schedule_hooks
from yoink_engine.library import HistoryRecord, LibraryStore
from yoink_engine.locks import StoreLock
from yoink_engine.log import get_logger, record_last_error, redact_text
from yoink_engine.models import FormatInfo, MediaInfo
from yoink_engine.process import supports_pause_resume
from yoink_engine.protocol import PROTOCOL_VERSION, validate_params
from yoink_engine.queue import DownloadPolicy, DownloadQueue, QueueItem, QueueStore
from yoink_engine.ytdlp import (
    DownloadControl,
    PlaylistInfo,
    Section,
    download,
    probe,
    probe_playlist,
)

EventCallback = Callable[[int, str, dict[str, Any]], None]


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def format_to_dict(fmt: FormatInfo) -> dict[str, Any]:
    return {
        "format_id": fmt.format_id,
        "ext": fmt.ext,
        "vcodec": fmt.vcodec,
        "acodec": fmt.acodec,
        "width": fmt.width,
        "height": fmt.height,
        "fps": fmt.fps,
        "tbr": fmt.tbr,
        "filesize": fmt.filesize,
        "filesize_approx": fmt.filesize_approx,
        "format_note": fmt.format_note,
        "protocol": fmt.protocol,
        "language": fmt.language,
        "has_video": fmt.has_video,
        "has_audio": fmt.has_audio,
        "label": fmt.label,
    }


def media_info_to_dict(info: MediaInfo) -> dict[str, Any]:
    return {
        "id": info.id,
        "title": info.title,
        "uploader": info.uploader,
        "channel": info.channel,
        "duration": info.duration,
        "view_count": info.view_count,
        "like_count": info.like_count,
        "upload_date": info.upload_date,
        "webpage_url": info.webpage_url,
        "thumbnail_url": info.thumbnail_url,
        "description": info.description,
        "categories": list(info.categories),
        "tags": list(info.tags),
        "is_live": info.is_live,
        "video_formats": [format_to_dict(fmt) for fmt in info.video_formats],
        "audio_formats": [format_to_dict(fmt) for fmt in info.audio_formats],
    }


def playlist_info_to_dict(info: PlaylistInfo) -> dict[str, Any]:
    return {
        "title": info.title,
        "entries": [
            {
                "url": entry.url,
                "title": entry.title,
                "id": entry.id,
                "uploader": entry.uploader,
                "duration": entry.duration,
            }
            for entry in info.entries
        ],
    }


def history_to_dict(record: HistoryRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "url": record.url,
        "title": record.title,
        "uploader": record.uploader,
        "format_id": record.format_id,
        "container": record.container,
        "path": record.path,
        "size": record.size,
        "status": record.status,
        "started_at": record.started_at,
        "finished_at": record.finished_at,
        "duration_s": record.duration_s,
        "avg_speed": record.avg_speed,
        "error_reason": record.error_reason,
        "mode": record.mode,
        "section": record.section,
    }


@dataclasses.dataclass(slots=True)
class _ActiveItem:
    item: QueueItem
    control: DownloadControl
    record_id: int | None = None
    paused: bool = False


class EngineService:
    """Local-first download engine service with explicit lifecycle."""

    def __init__(
        self,
        config: AppConfig | None = None,
        *,
        queue_store: QueueStore | None = None,
        library: LibraryStore | None = None,
        lock_path: Path | bool | None = None,
        logger: logging.Logger | None = None,
        probe_func: Callable[..., MediaInfo] | None = None,
        playlist_probe_func: Callable[..., PlaylistInfo] | None = None,
        download_func: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config or load_config()
        self.queue_store = queue_store or QueueStore()
        self._owns_library = library is None
        self.library = library or LibraryStore()
        self._lock = (
            None
            if lock_path is False
            else StoreLock(lock_path if isinstance(lock_path, Path) else None, purpose="engine")
        )
        self.logger = logger or get_logger("engine")
        self._probe = probe_func or probe
        self._probe_playlist = playlist_probe_func or probe_playlist
        self._download = download_func or download
        self._cond = threading.Condition(threading.RLock())
        self._queue: DownloadQueue = DownloadQueue()
        self._active: dict[str, _ActiveItem] = {}
        self._progress: dict[str, dict[str, Any]] = {}
        self._failure_reasons: dict[str, str] = {}
        self._removed_ids: set[str] = set()
        self._listeners: list[EventCallback] = []
        self._listener_lock = threading.RLock()
        self._event_seq = 0
        self._workers: list[threading.Thread] = []
        self._started = False
        self._stopping = False
        self._started_at = _now_iso()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @property
    def started(self) -> bool:
        return self._started

    @property
    def last_seq(self) -> int:
        with self._lock_guard():
            return self._event_seq

    def start(self) -> None:
        with self._lock_guard():
            if self._started:
                return
            if self._lock is not None:
                self._lock.acquire()
            try:
                self._queue = self.queue_store.load()
                self.library.mark_interrupted()
                self._stopping = False
                self._started = True
                # Persist the running->interrupted normalization on load.
                self._persist_locked()
                workers = max(1, int(self.config.max_concurrent_downloads))
                for index in range(workers):
                    thread = threading.Thread(
                        target=self._worker_loop,
                        name=f"yoink-worker-{index + 1}",
                        daemon=True,
                    )
                    self._workers.append(thread)
            except Exception:
                self._started = False
                if self._lock is not None:
                    self._lock.release()
                raise
        for thread in list(self._workers):
            thread.start()
        with self._cond:
            self._cond.notify_all()
        self.logger.info(
            "engine started (workers=%s, queue_items=%s, socket_config=%s)",
            len(self._workers),
            len(self._queue.items),
            self.config.socket_path or "default",
        )

    def shutdown(self, *, timeout: float = 10.0) -> None:
        with self._cond:
            if not self._started and not self._workers:
                if self._lock is not None:
                    self._lock.release()
                return
            self._stopping = True
            active = list(self._active.values())
            for entry in active:
                entry.control.cancel()
            self._cond.notify_all()
        deadline = time.monotonic() + max(0.1, timeout)
        for thread in list(self._workers):
            remaining = max(0.0, deadline - time.monotonic())
            thread.join(timeout=remaining)
        # Any worker still running has already had its child terminated; mark
        # remaining active items interrupted so a restart can resume them.
        with self._cond:
            for item_id, entry in list(self._active.items()):
                item = entry.item
                item.status = "interrupted"
                item.error = "Interrupted by shutdown"
                if entry.record_id is not None:
                    with contextlib.suppress(Exception):
                        self.library.record_finish(
                            entry.record_id,
                            status="interrupted",
                            error="Interrupted by shutdown",
                        )
                self._active.pop(item_id, None)
                self._progress.pop(item_id, None)
                self._emit_locked(
                    "failed",
                    {
                        **self._item_snapshot_locked(item),
                        "reason": ErrorReason.INTERRUPTED.value,
                    },
                )
            self._persist_locked()
            self._started = False
            self._workers = []
            self._cond.notify_all()
        if self._lock is not None:
            self._lock.release()
        self.logger.info("engine stopped")

    def close(self) -> None:
        self.shutdown()
        if self._owns_library:
            with contextlib.suppress(Exception):
                self.library.close()

    def __enter__(self) -> EngineService:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextlib.contextmanager
    def _lock_guard(self):
        with self._cond:
            yield

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def add_listener(self, callback: EventCallback) -> Callable[[], None]:
        with self._listener_lock:
            self._listeners.append(callback)

        def _remove() -> None:
            with self._listener_lock, contextlib.suppress(ValueError):
                self._listeners.remove(callback)

        return _remove

    def _emit_locked(self, event: str, data: dict[str, Any]) -> None:
        self._event_seq += 1
        seq = self._event_seq
        envelope_data = dict(data)
        for callback in list(self._listeners):
            try:
                callback(seq, event, envelope_data)
            except Exception:
                self.logger.exception("event listener failed for %s", event)

    def _emit(self, event: str, data: dict[str, Any]) -> None:
        with self._cond:
            self._emit_locked(event, data)

    # ------------------------------------------------------------------
    # Queue persistence and snapshots
    # ------------------------------------------------------------------

    def _persist_locked(self) -> None:
        with contextlib.suppress(Exception):
            self.queue_store.save(self._queue)

    def _item_snapshot_locked(self, item: QueueItem) -> dict[str, Any]:
        data = item.to_dict()
        # Local config may carry proxy/cookie arguments; never expose raw
        # yt-dlp arguments to remote clients or events.
        data.pop("extra_args", None)
        active = self._active.get(item.id)
        data["paused"] = bool(active and active.paused)
        data["progress"] = dict(self._progress.get(item.id, {})) or None
        if item.status == "failed":
            data["reason"] = self._failure_reasons.get(item.id) or classify_error(item.error).value
        elif item.status == "cancelled":
            data["reason"] = ErrorReason.CANCELLED.value
        elif item.status == "interrupted":
            data["reason"] = ErrorReason.INTERRUPTED.value
        return data

    def _find_locked(self, item_id: str) -> QueueItem:
        for item in self._queue.items:
            if item.id == item_id:
                return item
        raise EngineError(
            f"No queue item with id {item_id!r}",
            code="not_found",
            reason="not_found",
            hint="Run 'yoink queue list' to see current item ids.",
        )

    def snapshot(self) -> dict[str, Any]:
        with self._cond:
            return {
                "engine_version": __version__,
                "protocol_version": PROTOCOL_VERSION,
                "started_at": self._started_at,
                "event_seq": self._event_seq,
                "queue": [self._item_snapshot_locked(item) for item in self._queue.items],
                "stats": self.library.stats(),
                "active": sorted(self._active),
            }

    def queue_list(self) -> list[dict[str, Any]]:
        with self._cond:
            return [self._item_snapshot_locked(item) for item in self._queue.items]

    def queue_get(self, item_id: str) -> dict[str, Any]:
        with self._cond:
            item = self._find_locked(item_id)
            return self._item_snapshot_locked(item)

    # ------------------------------------------------------------------
    # Probe / enqueue / controls
    # ------------------------------------------------------------------

    def probe(
        self,
        url: str,
        *,
        playlist: bool = False,
        playlist_items: str | None = None,
    ) -> dict[str, Any]:
        probe_params: dict[str, Any] = {"url": url, "playlist": playlist}
        if playlist_items is not None:
            probe_params["playlist_items"] = playlist_items
        cleaned_probe = validate_params("probe", probe_params)
        url = cleaned_probe["url"]
        playlist = cleaned_probe.get("playlist", False)
        playlist_items = cleaned_probe.get("playlist_items")
        extra_args = list(self.config.ytdlp_args)
        try:
            if playlist:
                playlist_info = self._probe_playlist(url, extra_args=extra_args)
                data = playlist_info_to_dict(playlist_info)
                if playlist_items:
                    try:
                        indices = _parse_playlist_items(playlist_items, len(playlist_info.entries))
                    except ValueError as exc:
                        raise EngineError(
                            f"Invalid playlist_items: {exc}",
                            code="invalid_params",
                            reason="invalid_params",
                        ) from exc
                    data["entries"] = [
                        {
                            "url": entry.url,
                            "title": entry.title,
                            "id": entry.id,
                            "uploader": entry.uploader,
                            "duration": entry.duration,
                        }
                        for entry in (playlist_info.entries[i - 1] for i in indices)
                    ]
                return data
            media_info = self._probe(url, extra_args=extra_args)
            return media_info_to_dict(media_info)
        except DownloadError as exc:
            record_last_error(str(exc), context="probe")
            raise

    def enqueue(
        self,
        url: str,
        *,
        mode: str | None = None,
        preset: str | None = None,
        title: str | None = None,
        section: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self._started:
            raise EngineError(
                "EngineService is not started",
                code="invalid_state",
                reason="invalid_state",
                hint="Call start() before enqueueing items.",
            )
        enqueue_params: dict[str, Any] = {"url": url}
        if mode is not None:
            enqueue_params["mode"] = mode
        if preset is not None:
            enqueue_params["preset"] = preset
        if title is not None:
            enqueue_params["title"] = title
        if section is not None:
            enqueue_params["section"] = section
        cleaned_enqueue = validate_params("queue.enqueue", enqueue_params)
        url = cleaned_enqueue["url"]
        mode = cleaned_enqueue.get("mode")
        preset = cleaned_enqueue.get("preset")
        title = cleaned_enqueue.get("title")
        section = cleaned_enqueue.get("section")
        preset_obj = None
        if preset is not None:
            if preset not in self.config.presets:
                raise EngineError(
                    f"Unknown preset {preset!r}",
                    code="not_found",
                    reason="not_found",
                    hint="Available presets: " + ", ".join(sorted(self.config.presets)),
                )
            preset_obj = self.config.presets[preset]
        policy = DownloadPolicy.from_config(self.config, preset=preset_obj)
        if mode is not None:
            policy = dataclasses.replace(policy, mode=mode)
        if not str(self.config.download_dir):
            raise EngineError("Download directory is not configured", code="invalid_config")
        section_obj: Section | None = None
        if section is not None:
            section_obj = Section(
                start=float(section.get("start", 0.0)),
                end=(float(section["end"]) if section.get("end") is not None else None),
                precise=bool(section.get("precise", False)),
            )
        info = self._probe(url, extra_args=self.config.ytdlp_args)
        # Defense in depth: the generated output template must remain inside
        # the configured download directory even if probe metadata is hostile.
        item = QueueItem.from_media(
            info,
            policy,
            section=section_obj,
            title=title,
        )
        self._ensure_output_in_policy(item)
        with self._cond:
            self._queue.add(item)
            self._persist_locked()
            snapshot = self._item_snapshot_locked(item)
            self._emit_locked("queued", snapshot)
            self._cond.notify_all()
        self.logger.info("enqueued item %s (%s)", item.id, redact_text(item.title or item.url))
        return snapshot

    def _ensure_output_in_policy(self, item: QueueItem) -> None:
        root = self.config.download_dir.expanduser().resolve()
        template = Path(item.out_template).expanduser()
        # Templates contain yt-dlp placeholders in the filename, not the parent.
        resolved_parent = template.parent.resolve()
        if resolved_parent != root and root not in resolved_parent.parents:
            raise EngineError(
                "Refusing to write outside the configured download directory",
                code="forbidden",
                reason="forbidden",
                hint=f"Configured download directory: {root}",
            )

    def _require_active(self, item_id: str) -> tuple[QueueItem, _ActiveItem]:
        item = self._find_locked(item_id)
        active = self._active.get(item_id)
        if active is None:
            raise EngineError(
                f"Queue item {item_id!r} is not running",
                code="invalid_state",
                reason="invalid_state",
                hint=f"Current status: {item.status}",
            )
        return item, active

    def pause_item(self, item_id: str) -> dict[str, Any]:
        with self._cond:
            item, active = self._require_active(item_id)
            if active.paused:
                return self._item_snapshot_locked(item)
            if not active.control.pause_or_defer():
                raise EngineError(
                    "Pause/resume is not supported on this platform",
                    code="unsupported",
                    reason=ErrorReason.UNSUPPORTED.value,
                    hint="Cancel and retry the item instead.",
                )
            active.paused = True
            self._emit_locked(
                "progress",
                {
                    **self._item_snapshot_locked(item),
                    "paused": True,
                    "state": "paused",
                },
            )
            return self._item_snapshot_locked(item)

    def resume_item(self, item_id: str) -> dict[str, Any]:
        with self._cond:
            item, active = self._require_active(item_id)
            if not active.paused:
                return self._item_snapshot_locked(item)
            if not active.control.resume():
                raise EngineError(
                    "Could not resume the download process",
                    code="unsupported",
                    reason=ErrorReason.UNSUPPORTED.value,
                )
            active.paused = False
            self._emit_locked(
                "progress",
                {
                    **self._item_snapshot_locked(item),
                    "paused": False,
                    "state": "resumed",
                },
            )
            return self._item_snapshot_locked(item)

    def cancel_item(self, item_id: str, *, wait: float = 2.0) -> dict[str, Any]:
        with self._cond:
            item = self._find_locked(item_id)
            if item.status == "running":
                active = self._active.get(item_id)
                if active is not None:
                    active.control.cancel()
                    active.paused = False
                self._cond.notify_all()
            elif item.status in ("pending", "interrupted"):
                item.status = "cancelled"
                item.error = "Cancelled"
                self._persist_locked()
                snapshot = self._item_snapshot_locked(item)
                self._emit_locked("cancelled", snapshot)
                return snapshot
            else:
                return self._item_snapshot_locked(item)
        # Give the worker a brief window to finalize for deterministic clients.
        if wait > 0:
            deadline = time.monotonic() + wait
            with self._cond:
                while (
                    time.monotonic() < deadline
                    and item.status == "running"
                    and item_id not in self._removed_ids
                ):
                    self._cond.wait(timeout=min(0.1, max(0.0, deadline - time.monotonic())))
                if item_id in self._removed_ids:
                    return {
                        "id": item_id,
                        "status": "cancelled",
                        "removed": True,
                    }
                snapshot = self._item_snapshot_locked(item)
            return snapshot
        with self._cond:
            return self._item_snapshot_locked(item)

    def retry_item(self, item_id: str) -> dict[str, Any]:
        with self._cond:
            item = self._find_locked(item_id)
            if item.status not in ("failed", "cancelled", "interrupted"):
                raise EngineError(
                    f"Queue item {item_id!r} is not retryable (status: {item.status})",
                    code="invalid_state",
                    reason="invalid_state",
                    hint="Only failed, cancelled, or interrupted items can be retried.",
                )
            item.status = "pending"
            item.error = ""
            self._progress.pop(item_id, None)
            self._failure_reasons.pop(item_id, None)
            self._removed_ids.discard(item_id)
            self._persist_locked()
            snapshot = self._item_snapshot_locked(item)
            self._emit_locked("queued", snapshot)
            self.logger.info("retrying item %s", item.id)
            self._cond.notify_all()
            return snapshot

    def remove_item(self, item_id: str) -> dict[str, Any]:
        removed = False
        with self._cond:
            item = self._find_locked(item_id)
            if item.status == "running":
                active = self._active.get(item_id)
                if active is not None:
                    active.control.cancel()
                    active.paused = False
                self._removed_ids.add(item_id)
                # Remove from the visible queue immediately; the worker will
                # finalize history and discard runtime state when it exits.
                self._queue.items = [entry for entry in self._queue.items if entry.id != item_id]
                removed = True
            else:
                self._queue.items = [entry for entry in self._queue.items if entry.id != item_id]
                removed = True
                self._progress.pop(item_id, None)
            if removed:
                self._persist_locked()
                self._cond.notify_all()
        if not removed:
            raise EngineError(f"No queue item with id {item_id!r}", code="not_found")
        self.logger.info("removed item %s", item_id)
        return {"id": item_id, "removed": True}

    # ------------------------------------------------------------------
    # History
    # ------------------------------------------------------------------

    def history_list(
        self,
        query: str = "",
        *,
        limit: int = 100,
        offset: int = 0,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        records = self.library.list_records(
            query,
            limit=limit,
            offset=offset,
            status=status,
        )
        return [history_to_dict(record) for record in records]

    def history_get(self, record_id: int) -> dict[str, Any]:
        record = self.library.get(record_id)
        if record is None:
            raise EngineError(
                f"No history record with id {record_id}",
                code="not_found",
                reason="not_found",
            )
        return history_to_dict(record)

    def history_stats(self) -> dict[str, Any]:
        return self.library.stats()

    # ------------------------------------------------------------------
    # Worker execution
    # ------------------------------------------------------------------

    def _next_pending_locked(self) -> QueueItem | None:
        for item in self._queue.items:
            if item.status == "pending" and item.id not in self._active:
                return item
        return None

    def _worker_loop(self) -> None:
        while True:
            with self._cond:
                while not self._stopping:
                    item = self._next_pending_locked()
                    if item is not None:
                        break
                    self._cond.wait(timeout=0.5)
                if self._stopping:
                    return
                assert item is not None
                item.status = "running"
                item.error = ""
                control = DownloadControl()
                entry = _ActiveItem(item=item, control=control)
                self._active[item.id] = entry
                self._progress[item.id] = {}
                self._persist_locked()
                try:
                    entry.record_id = self.library.record_start(item)
                except Exception:
                    entry.record_id = None
                    self.logger.exception("failed to write history start for %s", item.id)
                snapshot = self._item_snapshot_locked(item)
                self._emit_locked("started", snapshot)
            self._run_item(entry)

    def _run_item(self, entry: _ActiveItem) -> None:
        item = entry.item
        start_time = time.monotonic()
        done_path = ""
        last_size: float | None = None
        failure: BaseException | None = None
        cancelled = False
        try:
            for event in self._download(
                item.url,
                selector=item.selector,
                out_template=item.out_template,
                extract_audio=item.extract_audio,
                extra_args=item.extra_args,
                section=item.section,
                expected_bytes=item.expected_bytes,
                merge_format=item.merge_format,
                audio_format=item.audio_format,
                audio_quality=item.audio_quality,
                control=entry.control,
                concurrent_fragments=item.concurrent_fragments,
                rate_limit=item.rate_limit,
                write_subtitles=item.write_subtitles,
                embed_metadata=item.embed_metadata,
                embed_thumbnail=item.embed_thumbnail,
                keep_original=item.keep_original,
            ):
                if entry.control.cancelled:
                    cancelled = True
                if event.kind == "download":
                    if event.total:
                        last_size = event.total
                    progress = {
                        "downloaded": event.downloaded,
                        "total": event.total,
                        "speed": event.speed,
                        "eta": event.eta,
                        "status": event.status,
                    }
                    with self._cond:
                        self._progress[item.id] = progress
                        self._emit_locked(
                            "progress",
                            {
                                **self._item_snapshot_locked(item),
                                "downloaded": event.downloaded,
                                "total": event.total,
                                "speed": event.speed,
                                "eta": event.eta,
                            },
                        )
                elif event.kind == "postprocess":
                    with self._cond:
                        self._emit_locked(
                            "postprocess",
                            {
                                **self._item_snapshot_locked(item),
                                "section": event.section,
                                "filename": event.filename,
                            },
                        )
                elif event.kind == "done":
                    if event.filename:
                        done_path = event.filename
                elif event.kind == "error":
                    text = event.text or ""
                    if entry.control.cancelled or "cancel" in text.lower():
                        cancelled = True
                    elif failure is None:
                        failure = DownloadError(text or "Download failed", classify_error(text))
        except DownloadError as exc:
            if exc.reason is ErrorReason.CANCELLED or entry.control.cancelled:
                cancelled = True
            else:
                failure = exc
        except Exception as exc:
            failure = exc
        if entry.control.cancelled:
            cancelled = True

        duration = time.monotonic() - start_time
        hook_event = ""
        event_data: dict[str, Any] = {}
        with self._cond:
            # If an earlier shutdown timed out and already finalized this entry,
            # do not overwrite its interrupted state/event when the worker exits.
            if self._active.get(item.id) is not entry:
                return
            removed = item.id in self._removed_ids
            stopping = self._stopping
            self._active.pop(item.id, None)
            self._progress.pop(item.id, None)
            if removed:
                self._removed_ids.discard(item.id)
                status = "cancelled"
                event_name = "cancelled"
                event_data = self._item_snapshot_locked(item)
                event_data["status"] = "cancelled"
                event_data["removed"] = True
            elif cancelled and stopping:
                item.status = "interrupted"
                item.error = "Interrupted by shutdown"
                status = "interrupted"
                event_name = "failed"
                event_data = self._item_snapshot_locked(item)
                event_data["reason"] = ErrorReason.INTERRUPTED.value
            elif cancelled:
                item.status = "cancelled"
                item.error = "Cancelled"
                status = "cancelled"
                event_name = "cancelled"
                event_data = self._item_snapshot_locked(item)
            elif failure is not None:
                reason = (
                    failure.reason if isinstance(failure, DownloadError) else ErrorReason.UNKNOWN
                )
                message = failure.message if isinstance(failure, DownloadError) else str(failure)
                item.status = "failed"
                item.error = redact_text(str(message))
                self._failure_reasons[item.id] = reason.value
                status = "failed"
                event_name = "failed"
                event_data = self._item_snapshot_locked(item)
                event_data["reason"] = reason.value
                event_data["hint"] = failure.hint if isinstance(failure, DownloadError) else ""
                event_data["action"] = failure.action if isinstance(failure, DownloadError) else ""
                record_last_error(str(failure), context=f"item:{item.id}")
            else:
                item.status = "done"
                item.error = ""
                item.output_path = done_path
                status = "done"
                event_name = "done"
                event_data = self._item_snapshot_locked(item)
                event_data["path"] = done_path
                event_data["size"] = last_size
                event_data["duration_s"] = duration
            if entry.record_id is not None:
                with contextlib.suppress(Exception):
                    if status == "done":
                        self.library.record_finish(
                            entry.record_id,
                            status="done",
                            path=done_path,
                            size=last_size,
                            duration_s=duration,
                        )
                    elif status == "cancelled":
                        self.library.record_finish(entry.record_id, status="cancelled")
                    elif status == "interrupted":
                        self.library.record_finish(
                            entry.record_id,
                            status="interrupted",
                            error=item.error,
                            duration_s=duration,
                        )
                    else:
                        self.library.record_finish(
                            entry.record_id,
                            status="failed",
                            error=item.error,
                            duration_s=duration,
                        )
            if not removed:
                self._persist_locked()
            self._emit_locked(event_name, event_data)
            self._cond.notify_all()
            if not removed:
                hook_event = event_name
        if hook_event:
            schedule_hooks(self.config, hook_event, event_data, logger=self.logger)
        self.logger.info(
            "item %s %s%s",
            item.id,
            item.status,
            f" ({redact_text(item.error)})" if item.error else "",
        )
        if failure is not None:
            self.logger.warning("download item %s failed: %s", item.id, redact_text(str(failure)))


def _parse_playlist_items(spec: str, max_items: int | None = None) -> list[int]:
    """Small local copy of the legacy playlist item selector parser."""
    indices: set[int] = set()
    for part in (piece.strip() for piece in spec.split(",") if piece.strip()):
        if "-" in part:
            start_s, end_s = part.split("-", 1)
            try:
                start_val = int(start_s) if start_s.strip() else 1
                if end_s.strip():
                    end_val = int(end_s)
                elif max_items is not None:
                    end_val = max_items
                else:
                    end_val = start_val
            except ValueError as exc:
                raise ValueError(f"invalid playlist range {part!r}") from exc
            if start_val < 1:
                raise ValueError("playlist indices start at 1")
            if start_val <= end_val:
                for index in range(start_val, end_val + 1):
                    if max_items is None or index <= max_items:
                        indices.add(index)
        else:
            try:
                value = int(part)
            except ValueError as exc:
                raise ValueError(f"invalid playlist index {part!r}") from exc
            if value < 1:
                raise ValueError("playlist indices start at 1")
            if max_items is None or value <= max_items:
                indices.add(value)
    return sorted(indices)


def engine_capabilities(config: AppConfig | None = None) -> dict[str, Any]:
    """Capabilities and limits advertised in the ``hello`` handshake."""
    cfg = config or AppConfig()
    return {
        "platform": platform.system().lower(),
        "python": platform.python_version(),
        "pause_resume": supports_pause_resume(),
        "max_concurrent_downloads": cfg.max_concurrent_downloads,
        "features": [
            "queue",
            "history",
            "hooks",
            "logging",
            "support_bundle",
            "concurrent_downloads",
            "snapshot_resync",
        ],
        "limits": {
            "max_line_bytes": 1_048_576,
            "max_clients": 32,
            "max_outbound_events": 256,
            "max_request_id_chars": 128,
        },
    }


__all__ = [
    "EngineService",
    "engine_capabilities",
    "format_to_dict",
    "history_to_dict",
    "media_info_to_dict",
    "playlist_info_to_dict",
]
