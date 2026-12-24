"""Shared helper factories for engine tests.

Kept in a uniquely named module so ``from conftest import ...`` never
collides across test directories (pytest's default prepend import mode gives
every ``conftest.py`` the same top-level module name).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from yoink_engine.config import AppConfig
from yoink_engine.library import LibraryStore
from yoink_engine.models import FormatInfo, MediaInfo
from yoink_engine.queue import QueueItem, QueueStore
from yoink_engine.service import EngineService
from yoink_engine.ytdlp import (
    DownloadControl,
    PlaylistEntry,
    PlaylistInfo,
    ProgressEvent,
)


def make_media_info(
    url: str = "https://example.com/watch?v=abc",
    title: str = "Test Video",
    uploader: str = "Test Channel",
) -> MediaInfo:
    video = FormatInfo(
        format_id="137",
        ext="mp4",
        vcodec="avc1",
        acodec="none",
        height=1080,
        fps=30,
        filesize=10_000_000,
    )
    audio = FormatInfo(
        format_id="140",
        ext="m4a",
        vcodec="none",
        acodec="mp4a",
        filesize=2_000_000,
    )
    return MediaInfo(
        id="abc123",
        title=title,
        uploader=uploader,
        channel=uploader,
        duration=120.0,
        webpage_url=url,
        video_formats=[video],
        audio_formats=[audio],
    )


def make_download(
    events: list[ProgressEvent] | None = None,
    *,
    delay: float = 0.0,
    gate: threading.Event | None = None,
    on_start: Callable[[DownloadControl, dict[str, Any]], None] | None = None,
) -> Callable[..., Iterator[ProgressEvent]]:
    """Build a deterministic fake ``download()`` generator."""

    def _download(url: str, **kwargs: Any) -> Iterator[ProgressEvent]:
        control = kwargs.get("control")
        if on_start is not None:
            on_start(control, {"url": url, **kwargs})
        if delay:
            time.sleep(delay)
        if gate is not None:
            while not gate.wait(0.02):
                if control is not None and control.cancelled:
                    yield ProgressEvent(kind="error", text="Cancelled")
                    return
        if events is not None:
            for event in events:
                if control is not None and control.cancelled:
                    yield ProgressEvent(kind="error", text="Cancelled")
                    return
                yield event
                if delay:
                    time.sleep(delay)
            return
        if control is not None and control.cancelled:
            yield ProgressEvent(kind="error", text="Cancelled")
            return
        yield ProgressEvent(
            kind="download",
            status="downloading",
            downloaded=512,
            total=1024,
            speed=256.0,
            eta=2.0,
        )
        yield ProgressEvent(kind="done", filename=str(kwargs.get("out_template", "out")))

    return _download


def make_config(
    tmp_path: Path,
    *,
    download_dir: Path | None = None,
    **overrides: Any,
) -> AppConfig:
    config = AppConfig(download_dir=download_dir or tmp_path / "downloads")
    for key, value in overrides.items():
        setattr(config, key, value)
    return config


def make_service(
    tmp_path: Path,
    *,
    config: AppConfig | None = None,
    download_func: Callable[..., Iterator[ProgressEvent]] | None = None,
    probe_func: Callable[..., MediaInfo] | None = None,
    playlist_probe_func: Callable[..., PlaylistInfo] | None = None,
) -> EngineService:
    cfg = config or make_config(tmp_path)
    media = make_media_info()
    return EngineService(
        cfg,
        queue_store=QueueStore(tmp_path / "queue.json"),
        lock_path=False,
        probe_func=probe_func or (lambda url, **kw: media),
        playlist_probe_func=playlist_probe_func
        or (
            lambda url, **kw: PlaylistInfo(
                title="Playlist",
                entries=[
                    PlaylistEntry(url="https://example.com/watch?v=1", title="One", id="1"),
                    PlaylistEntry(url="https://example.com/watch?v=2", title="Two", id="2"),
                ],
            )
        ),
        download_func=download_func or make_download(),
    )


def seed_legacy_stores(tmp_path: Path) -> tuple[Path, Path]:
    """Write v1-style queue/history data into the isolated data directory."""
    data = tmp_path / "data" / "yoinktui"
    data.mkdir(parents=True, exist_ok=True)
    queue_path = data / "queue.json"
    queue_path.write_text(
        """{
  "version": 1,
  "items": [
    {
      "id": "legacy000001",
      "url": "https://example.com/watch?v=legacy",
      "title": "Legacy Item",
      "uploader": "Old Channel",
      "selector": "137+140",
      "out_template": "/tmp/legacy.%(ext)s",
      "status": "running",
      "mode": "video"
    }
  ]
}""",
        encoding="utf-8",
    )
    db_path = data / "library.db"
    store = LibraryStore(db_path)
    item = QueueItem(
        id="legacy000001",
        url="https://example.com/watch?v=legacy",
        title="Legacy Item",
        uploader="Old Channel",
    )
    store.record_start(item)
    store.close()
    return queue_path, db_path
