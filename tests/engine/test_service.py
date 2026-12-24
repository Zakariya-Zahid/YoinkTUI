"""EngineService lifecycle, concurrency, controls, history, and recovery tests."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from engine_test_helpers import make_config, make_download, make_media_info, seed_legacy_stores
from yoink_engine import __version__
from yoink_engine.errors import DownloadError, EngineError, ErrorReason
from yoink_engine.library import LibraryStore
from yoink_engine.log import read_last_error
from yoink_engine.models import MediaInfo
from yoink_engine.queue import QueueItem, QueueStore
from yoink_engine.service import EngineService, engine_capabilities
from yoink_engine.ytdlp import (
    DownloadControl,
    PlaylistEntry,
    PlaylistInfo,
    ProgressEvent,
    Section,
)

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")


def wait_until(
    predicate: Callable[[], Any], *, timeout: float = 5.0, interval: float = 0.01
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def wait_status(service: EngineService, item_id: str, status: str, *, timeout: float = 5.0) -> None:
    assert wait_until(
        lambda: service.queue_get(item_id)["status"] == status,
        timeout=timeout,
    ), f"item {item_id} never reached {status}: {service.queue_get(item_id)}"


# ---------------------------------------------------------------------------
# Lifecycle and validation
# ---------------------------------------------------------------------------


def test_service_lifecycle_restart_and_context_manager(
    service_factory: Callable[..., EngineService],
) -> None:
    svc = service_factory()
    assert svc.started is False
    with pytest.raises(EngineError) as excinfo:
        svc.enqueue("https://example.com/watch?v=abc")
    assert excinfo.value.code == "invalid_state"

    svc.start()
    svc.start()
    assert svc.started is True
    queued = svc.enqueue("https://example.com/watch?v=abc", title="Lifecycle")
    item_id = queued["id"]
    wait_status(svc, item_id, "done")

    svc.shutdown()
    assert svc.started is False
    svc.shutdown()  # idempotent
    persisted = QueueStore(svc.queue_store.path).load()
    assert [(item.id, item.status) for item in persisted.items] == [(item_id, "done")]

    svc.start()
    assert svc.queue_get(item_id)["status"] == "done"
    svc.shutdown()

    with service_factory() as managed:
        assert managed.started is True
    assert managed.started is False


def test_snapshot_and_capabilities(service_factory: Callable[..., EngineService]) -> None:
    svc = service_factory()
    snap = svc.snapshot()
    assert snap["engine_version"] == __version__
    assert snap["protocol_version"] == 1
    assert snap["queue"] == []
    assert snap["active"] == []
    assert snap["stats"]["total"] == 0
    assert isinstance(snap["event_seq"], int)

    svc.start()
    try:
        item = svc.enqueue("https://example.com/watch?v=abc")
        wait_status(svc, item["id"], "done")
        snap = svc.snapshot()
        assert snap["queue"][0]["status"] == "done"
        assert "extra_args" not in snap["queue"][0]
        caps = engine_capabilities(svc.config)
        assert caps["max_concurrent_downloads"] == svc.config.max_concurrent_downloads
        assert "pause_resume" in caps
        assert caps["limits"]["max_line_bytes"] == 1_048_576
        assert "queue" in caps["features"]
    finally:
        svc.shutdown()


def test_enqueue_probe_validation_and_policy(
    tmp_path: Any, service_factory: Callable[..., EngineService]
) -> None:
    seen_probe_args: list[list[str]] = []
    seen_download_args: list[list[str]] = []
    media = make_media_info()
    secret = "http://user:supersecret@proxy.invalid:8080"

    def fake_probe(url: str, **kwargs: Any) -> MediaInfo:
        seen_probe_args.append(list(kwargs.get("extra_args") or []))
        return media

    def fake_download(url: str, **kwargs: Any) -> Any:
        seen_download_args.append(list(kwargs.get("extra_args") or []))
        yield ProgressEvent(kind="download", status="downloading", downloaded=5, total=10)
        yield ProgressEvent(kind="done", filename="/tmp/policy.mp4")

    config = make_config(
        tmp_path,
        extra_args=("--proxy", secret),
        download_dir=tmp_path / "downloads",
    )
    svc = service_factory(config=config, probe_func=fake_probe, download_func=fake_download)
    events: list[tuple[int, str, dict[str, Any]]] = []
    svc.add_listener(lambda seq, event, data: events.append((seq, event, data)))
    svc.start()
    try:
        queued = svc.enqueue(
            "https://example.com/watch?v=abc",
            mode="audio",
            title="Custom",
            section={"start": 1.5, "end": 5.0, "precise": True},
        )
        assert queued["mode"] == "audio"
        assert queued["extract_audio"] is True
        assert queued["title"] == "Custom"
        assert queued["section"] == {"start": 1.5, "end": 5.0, "precise": True}
        assert queued["out_template"].startswith(str(config.download_dir))
        assert "extra_args" not in queued
        assert queued["paused"] is False
        assert queued["progress"] is None
        wait_status(svc, queued["id"], "done")

        assert seen_probe_args and seen_probe_args[0] == ["--proxy", secret]
        assert seen_download_args and seen_download_args[0] == ["--proxy", secret]
        assert events
        assert secret not in repr(events)
        assert all("extra_args" not in data for _seq, _event, data in events)
        done_data = next(data for _seq, event, data in events if event == "done")
        assert done_data["path"] == "/tmp/policy.mp4"
        assert done_data["size"] == 10
        assert done_data["duration_s"] >= 0

        with pytest.raises(EngineError) as excinfo:
            svc.enqueue("https://example.com/watch?v=abc", preset="missing")
        assert excinfo.value.code == "not_found"
        with pytest.raises(EngineError) as excinfo:
            svc.enqueue("ftp://example.com/video")
        assert excinfo.value.code == "invalid_params"
        with pytest.raises(EngineError) as excinfo:
            svc.enqueue("https://example.com/video", mode="bad")
        assert excinfo.value.code == "invalid_params"
        with pytest.raises(EngineError) as excinfo:
            svc.enqueue("https://example.com/video", title="x" * 501)
        assert excinfo.value.code == "invalid_params"
        with pytest.raises(EngineError) as excinfo:
            svc.probe("file:///etc/passwd")
        assert excinfo.value.code == "invalid_params"
        with pytest.raises(EngineError) as excinfo:
            svc.probe("https://example.com/video", playlist=True, playlist_items="")
        assert excinfo.value.code == "invalid_params"

        outside = QueueItem(
            url="https://example.com/v",
            out_template=str(tmp_path / "outside" / "video.%(ext)s"),
        )
        with pytest.raises(EngineError) as excinfo:
            svc._ensure_output_in_policy(outside)
        assert excinfo.value.code == "forbidden"
        sibling = QueueItem(
            url="https://example.com/v",
            out_template=str(tmp_path / "downloads-other" / "video.%(ext)s"),
        )
        with pytest.raises(EngineError) as excinfo:
            svc._ensure_output_in_policy(sibling)
        assert excinfo.value.code == "forbidden"
        inside = QueueItem(
            url="https://example.com/v",
            out_template=str(tmp_path / "downloads" / "video.%(ext)s"),
        )
        svc._ensure_output_in_policy(inside)
    finally:
        svc.shutdown()


def test_probe_playlist_selection_and_failure(
    tmp_path: Any, service_factory: Callable[..., EngineService]
) -> None:
    entries = [
        PlaylistEntry(
            url=f"https://example.com/watch?v={index}", title=f"Item {index}", id=str(index)
        )
        for index in range(1, 4)
    ]

    def playlist_probe(url: str, **kwargs: Any) -> PlaylistInfo:
        return PlaylistInfo(title="My Playlist", entries=entries)

    svc = service_factory(playlist_probe_func=playlist_probe)
    full = svc.probe("https://example.com/playlist", playlist=True)
    assert full["title"] == "My Playlist"
    assert [entry["id"] for entry in full["entries"]] == ["1", "2", "3"]
    selected = svc.probe("https://example.com/playlist", playlist=True, playlist_items="3,1-2")
    assert [entry["id"] for entry in selected["entries"]] == ["1", "2", "3"]
    only_two = svc.probe("https://example.com/playlist", playlist=True, playlist_items="2")
    assert [entry["id"] for entry in only_two["entries"]] == ["2"]
    empty = svc.probe("https://example.com/playlist", playlist=True, playlist_items="9")
    assert empty["entries"] == []
    for bad in ("0", "abc", "1-x"):
        with pytest.raises(EngineError) as excinfo:
            svc.probe("https://example.com/playlist", playlist=True, playlist_items=bad)
        assert excinfo.value.code == "invalid_params"

    def failing_probe(url: str, **kwargs: Any) -> MediaInfo:
        raise DownloadError(
            "login required token=supersecret",
            ErrorReason.AUTH,
            hint="use cookies",
            action="login",
        )

    failing = service_factory(probe_func=failing_probe)
    with pytest.raises(DownloadError):
        failing.probe("https://example.com/private")
    last = read_last_error()
    assert "context: probe" in last
    assert "supersecret" not in last
    assert "[redacted]" in last


# ---------------------------------------------------------------------------
# Events, failure classification, retry
# ---------------------------------------------------------------------------


def test_events_ordering_listener_removal_and_error_isolation(
    service_factory: Callable[..., EngineService],
) -> None:
    events: list[tuple[int, str, dict[str, Any]]] = []
    bad_calls: list[int] = []
    download = make_download(
        [
            ProgressEvent(
                kind="download",
                status="downloading",
                downloaded=256,
                total=1024,
                speed=128.0,
                eta=6.0,
            ),
            ProgressEvent(kind="postprocess", section="Merge", filename="/tmp/out.mp4"),
            ProgressEvent(kind="done", filename="/tmp/out.mp4"),
        ]
    )
    svc = service_factory(download_func=download)
    remove_events = svc.add_listener(lambda seq, event, data: events.append((seq, event, data)))

    def broken(seq: int, event: str, data: dict[str, Any]) -> None:
        bad_calls.append(seq)
        raise RuntimeError("listener crashed")

    svc.add_listener(broken)
    svc.start()
    try:
        item = svc.enqueue("https://example.com/watch?v=events", title="Events")
        wait_status(svc, item["id"], "done")
        names = [event for _seq, event, _data in events]
        assert names[:2] == ["queued", "started"]
        assert names[-3:] == ["progress", "postprocess", "done"]
        assert bad_calls
        seqs = [seq for seq, _event, _data in events]
        assert seqs == sorted(seqs)
        assert len(set(seqs)) == len(seqs)
        progress = next(data for _seq, event, data in events if event == "progress")
        assert progress["downloaded"] == 256
        assert progress["total"] == 1024
        assert progress["progress"]["status"] == "downloading"
        assert progress["paused"] is False
        done = next(data for _seq, event, data in events if event == "done")
        assert done["path"] == "/tmp/out.mp4"
        assert done["output_path"] == "/tmp/out.mp4"

        remove_events()
        remove_events()
        before = len(events)
        second = svc.enqueue("https://example.com/watch?v=events2", title="Second")
        wait_status(svc, second["id"], "done")
        assert len(events) == before
    finally:
        svc.shutdown()


def test_failure_classification_redaction_and_retry(
    service_factory: Callable[..., EngineService],
) -> None:
    attempts = {"count": 0}
    lock = threading.Lock()

    def download(url: str, **kwargs: Any) -> Any:
        with lock:
            attempts["count"] += 1
            attempt = attempts["count"]
        if attempt == 1:
            yield ProgressEvent(kind="error", text="ERROR: network timeout token=supersecret")
            return
        yield ProgressEvent(kind="download", status="downloading", downloaded=1, total=2)
        yield ProgressEvent(kind="done", filename="/tmp/retried.mp4")

    svc = service_factory(download_func=download)
    events: list[dict[str, Any]] = []
    svc.add_listener(lambda seq, event, data: events.append({"event": event, **data}))
    svc.start()
    try:
        item = svc.enqueue("https://example.com/watch?v=flaky", title="Flaky")
        item_id = item["id"]
        wait_status(svc, item_id, "failed")
        failed = svc.queue_get(item_id)
        assert failed["reason"] == "network"
        assert "timeout" in failed["error"]
        assert "supersecret" not in failed["error"]
        assert "[redacted]" in failed["error"]
        failed_event = next(event for event in events if event["event"] == "failed")
        assert failed_event["reason"] == "network"
        assert failed_event["status"] == "failed"
        history = svc.history_list(status="failed")
        assert len(history) == 1
        assert history[0]["id"] == int(history[0]["id"])
        assert "supersecret" not in (history[0].get("error_reason") or "")

        with pytest.raises(EngineError) as excinfo:
            svc.retry_item("missing")
        assert excinfo.value.code == "not_found"

        retried = svc.retry_item(item_id)
        assert retried["status"] == "pending"
        assert retried["error"] == ""
        wait_status(svc, item_id, "done")
        done = svc.queue_get(item_id)
        assert done["output_path"] == "/tmp/retried.mp4"
        assert "reason" not in done
        stats = svc.history_stats()
        assert stats["total"] == 2
        assert stats["done"] == 1
        assert stats["failed"] == 1
        with pytest.raises(EngineError) as excinfo:
            svc.retry_item(item_id)
        assert excinfo.value.code == "invalid_state"
    finally:
        svc.shutdown()


def test_download_error_reason_hint_action_and_exception_failure(
    service_factory: Callable[..., EngineService],
) -> None:
    def auth_fail(url: str, **kwargs: Any) -> Any:
        raise DownloadError(
            "login required password=supersecret",
            ErrorReason.AUTH,
            hint="use cookies",
            action="login",
        )

    svc = service_factory(download_func=auth_fail)
    events: list[dict[str, Any]] = []
    svc.add_listener(lambda seq, event, data: events.append({"event": event, **data}))
    svc.start()
    try:
        item = svc.enqueue("https://example.com/watch?v=auth", title="Auth")
        wait_status(svc, item["id"], "failed")
        assert svc.queue_get(item["id"])["reason"] == "auth"
        failed = next(event for event in events if event["event"] == "failed")
        assert failed["reason"] == "auth"
        assert failed["hint"] == "use cookies"
        assert failed["action"] == "login"
        assert "supersecret" not in failed["error"]
        assert svc.queue_get(item["id"])["reason"] == "auth"
    finally:
        svc.shutdown()

    def crash(url: str, **kwargs: Any) -> Any:
        raise RuntimeError("unexpected crash")

    crashing = service_factory(download_func=crash)
    crashing.start()
    try:
        item = crashing.enqueue("https://example.com/watch?v=crash", title="Crash")
        wait_status(crashing, item["id"], "failed")
        assert crashing.queue_get(item["id"])["reason"] == "unknown"
        assert "unexpected crash" in crashing.queue_get(item["id"])["error"]
    finally:
        crashing.shutdown()


# ---------------------------------------------------------------------------
# Controls: pause/resume/cancel/remove
# ---------------------------------------------------------------------------


def test_pause_resume_controls_and_unsupported_platform(
    service_factory: Callable[..., EngineService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download(gate=gate))
    events: list[dict[str, Any]] = []
    svc.add_listener(lambda seq, event, data: events.append({"event": event, **data}))
    svc.start()
    try:
        item = svc.enqueue("https://example.com/watch?v=pause", title="Pause")
        item_id = item["id"]
        wait_status(svc, item_id, "running")
        pending = svc.enqueue("https://example.com/watch?v=pending", title="Pending")

        with pytest.raises(EngineError) as excinfo:
            svc.pause_item(pending["id"])
        assert excinfo.value.code == "invalid_state"
        with pytest.raises(EngineError) as excinfo:
            svc.pause_item("missing")
        assert excinfo.value.code == "not_found"

        paused = svc.pause_item(item_id)
        assert paused["paused"] is True
        assert svc.queue_get(item_id)["paused"] is True
        assert svc.pause_item(item_id)["paused"] is True
        pause_event = next(
            event
            for event in events
            if event["event"] == "progress" and event.get("state") == "paused"
        )
        assert pause_event["paused"] is True

        resumed = svc.resume_item(item_id)
        assert resumed["paused"] is False
        assert svc.resume_item(item_id)["paused"] is False
        resume_event = next(
            event
            for event in events
            if event["event"] == "progress" and event.get("state") == "resumed"
        )
        assert resume_event["paused"] is False

        monkeypatch.setattr(DownloadControl, "pause_or_defer", lambda self: False)
        with pytest.raises(EngineError) as excinfo:
            svc.pause_item(item_id)
        assert excinfo.value.code == "unsupported"
        assert excinfo.value.reason == ErrorReason.UNSUPPORTED.value

        monkeypatch.setattr(DownloadControl, "pause_or_defer", lambda self: True)
        monkeypatch.setattr(DownloadControl, "resume", lambda self: False)
        assert svc.pause_item(item_id)["paused"] is True
        with pytest.raises(EngineError) as excinfo:
            svc.resume_item(item_id)
        assert excinfo.value.code == "unsupported"

        gate.set()
        wait_status(svc, item_id, "done")
    finally:
        gate.set()
        svc.shutdown()


def test_cancel_pending_and_running(service_factory: Callable[..., EngineService]) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download(gate=gate))
    events: list[dict[str, Any]] = []
    svc.add_listener(lambda seq, event, data: events.append({"event": event, **data}))
    svc.start()
    try:
        first = svc.enqueue("https://example.com/watch?v=run", title="Running")
        wait_status(svc, first["id"], "running")
        second = svc.enqueue("https://example.com/watch?v=wait", title="Waiting")
        assert svc.queue_get(second["id"])["status"] == "pending"

        cancelled_pending = svc.cancel_item(second["id"])
        assert cancelled_pending["status"] == "cancelled"
        assert cancelled_pending["reason"] == "cancelled"
        assert svc.cancel_item(second["id"])["status"] == "cancelled"

        cancelled_running = svc.cancel_item(first["id"])
        assert cancelled_running["status"] == "cancelled"
        assert cancelled_running["reason"] == "cancelled"
        assert cancelled_running["error"] == "Cancelled"
        cancelled_events = [
            event
            for event in events
            if event["event"] == "cancelled" and event["id"] == first["id"]
        ]
        assert cancelled_events
        history = svc.history_list(status="cancelled")
        assert [record["title"] for record in history] == ["Running"]

        # Cancelling a terminal item is a no-op returning its snapshot.
        assert svc.cancel_item(first["id"])["status"] == "cancelled"
        with pytest.raises(EngineError) as excinfo:
            svc.cancel_item("missing")
        assert excinfo.value.code == "not_found"
    finally:
        gate.set()
        svc.shutdown()


def test_remove_pending_done_and_running(
    service_factory: Callable[..., EngineService],
) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download(gate=gate))
    events: list[dict[str, Any]] = []
    svc.add_listener(lambda seq, event, data: events.append({"event": event, **data}))
    svc.start()
    try:
        running = svc.enqueue("https://example.com/watch?v=run", title="Running")
        wait_status(svc, running["id"], "running")
        pending = svc.enqueue("https://example.com/watch?v=wait", title="Waiting")
        assert svc.remove_item(pending["id"]) == {"id": pending["id"], "removed": True}
        assert [item["id"] for item in svc.queue_list()] == [running["id"]]

        assert svc.remove_item(running["id"]) == {"id": running["id"], "removed": True}
        assert svc.queue_list() == []
        assert wait_until(
            lambda: any(
                event["event"] == "cancelled"
                and event.get("id") == running["id"]
                and event.get("removed") is True
                for event in list(events)
            )
        )
        assert wait_until(
            lambda: any(
                record["title"] == "Running" and record["status"] == "cancelled"
                for record in svc.history_list()
            )
        )
        assert svc.queue_list() == []

        with pytest.raises(EngineError) as excinfo:
            svc.remove_item("missing")
        assert excinfo.value.code == "not_found"

        # Removing a pending item creates no history record. Keep the single
        # worker occupied so the item cannot race from pending to running.
        blocker = svc.enqueue("https://example.com/watch?v=blocker", title="Blocker")
        wait_status(svc, blocker["id"], "running")
        pending_again = svc.enqueue("https://example.com/watch?v=wait2", title="Waiting2")
        svc.remove_item(pending_again["id"])
        assert all(record["title"] != "Waiting2" for record in svc.history_list())
    finally:
        gate.set()
        svc.shutdown()


def test_shutdown_interrupts_running_items_and_persists(
    tmp_path: Any,
    service_factory: Callable[..., EngineService],
) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download(gate=gate))
    events: list[dict[str, Any]] = []
    svc.add_listener(lambda seq, event, data: events.append({"event": event, **data}))
    svc.start()
    item = svc.enqueue("https://example.com/watch?v=shutdown", title="Shutdown")
    item_id = item["id"]
    wait_status(svc, item_id, "running")
    svc.shutdown(timeout=2.0)
    gate.set()
    assert svc.started is False
    assert svc.queue_get(item_id)["status"] == "interrupted"
    assert svc.queue_get(item_id)["error"] == "Interrupted by shutdown"
    assert svc.queue_get(item_id)["reason"] == "interrupted"
    assert any(
        event["event"] == "failed"
        and event.get("id") == item_id
        and event.get("reason") == "interrupted"
        for event in events
    )
    persisted = QueueStore(svc.queue_store.path).load()
    assert persisted.items[0].status == "interrupted"
    store = LibraryStore(svc.library.path)
    try:
        records = store.list_records()
    finally:
        store.close()
    assert records[0].status == "interrupted"
    assert records[0].error_reason == "Interrupted by shutdown"


def test_shutdown_finalizes_unresponsive_worker_once(
    service_factory: Callable[..., EngineService],
) -> None:
    release = threading.Event()

    def stubborn(url: str, **kwargs: Any) -> Any:
        release.wait(timeout=5.0)
        yield ProgressEvent(kind="done", filename="/tmp/late.mp4")

    svc = service_factory(download_func=stubborn)
    events: list[dict[str, Any]] = []
    svc.add_listener(lambda seq, event, data: events.append({"event": event, **data}))
    svc.start()
    item = svc.enqueue("https://example.com/watch?v=stubborn", title="Stubborn")
    item_id = item["id"]
    wait_status(svc, item_id, "running")
    svc.shutdown(timeout=0.15)
    assert svc.queue_get(item_id)["status"] == "interrupted"
    release.set()
    time.sleep(0.2)
    assert svc.queue_get(item_id)["status"] == "interrupted"
    failed_events = [
        event
        for event in events
        if event["event"] in ("failed", "done") and event.get("id") == item_id
    ]
    assert len(failed_events) == 1
    assert failed_events[0]["event"] == "failed"
    assert failed_events[0]["reason"] == "interrupted"


# ---------------------------------------------------------------------------
# Concurrency and recovery
# ---------------------------------------------------------------------------


def test_concurrent_worker_limit(
    tmp_path: Any, service_factory: Callable[..., EngineService]
) -> None:
    gate = threading.Event()
    lock = threading.Lock()
    state = {"active": 0, "max_active": 0}

    def tracked(url: str, **kwargs: Any) -> Any:
        control = kwargs.get("control")
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        try:
            while not gate.wait(0.02):
                if control is not None and control.cancelled:
                    yield ProgressEvent(kind="error", text="Cancelled")
                    return
            yield ProgressEvent(kind="done", filename=f"/tmp/{url.rsplit('=', 1)[-1]}.mp4")
        finally:
            with lock:
                state["active"] -= 1

    config = make_config(tmp_path, max_concurrent_downloads=2)
    svc = service_factory(config=config, download_func=tracked)
    svc.start()
    try:
        ids = [
            svc.enqueue(f"https://example.com/watch?v={index}", title=f"Item {index}")["id"]
            for index in range(4)
        ]
        assert wait_until(
            lambda: sum(1 for item in svc.queue_list() if item["status"] == "running") == 2
        )
        statuses = [item["status"] for item in svc.queue_list()]
        assert statuses.count("running") == 2
        assert statuses.count("pending") == 2
        assert state["max_active"] == 2
        gate.set()
        for item_id in ids:
            wait_status(svc, item_id, "done")
        assert state["max_active"] == 2
        assert len(svc._workers) == 2
    finally:
        gate.set()
        svc.shutdown()


def test_recovery_normalizes_running_and_retries_legacy_stores(
    tmp_path: Any,
) -> None:
    seed_legacy_stores(tmp_path)
    config = make_config(tmp_path)
    svc = EngineService(
        config,
        lock_path=False,
        probe_func=lambda url, **kwargs: make_media_info(),
        download_func=make_download([ProgressEvent(kind="done", filename="/tmp/legacy.%(ext)s")]),
    )
    svc.start()
    try:
        items = svc.queue_list()
        assert len(items) == 1
        assert items[0]["id"] == "legacy000001"
        assert items[0]["status"] == "interrupted"
        assert items[0]["reason"] == "interrupted"
        persisted = QueueStore().load()
        assert persisted.items[0].status == "interrupted"
        history = svc.history_list()
        assert len(history) == 1
        assert history[0]["status"] == "interrupted"
        assert history[0]["error_reason"] == "Interrupted before completion"

        svc.retry_item("legacy000001")
        wait_status(svc, "legacy000001", "done")
        assert svc.queue_get("legacy000001")["output_path"] == "/tmp/legacy.%(ext)s"
        assert svc.history_stats()["done"] == 1
        assert svc.history_stats()["interrupted"] == 1
    finally:
        svc.shutdown()


def test_start_resumes_pending_items_from_disk(
    tmp_path: Any, service_factory: Callable[..., EngineService]
) -> None:
    queue_store = QueueStore(tmp_path / "queue.json")
    queue = queue_store.load()
    pending = QueueItem(
        url="https://example.com/watch?v=pending",
        title="Pending Recovery",
        out_template=str(tmp_path / "downloads" / "pending.%(ext)s"),
    )
    queue.add(pending)
    queue_store.save(queue)

    svc = service_factory()
    svc.queue_store = queue_store
    svc.start()
    try:
        wait_status(svc, pending.id, "done")
        assert svc.queue_get(pending.id)["title"] == "Pending Recovery"
    finally:
        svc.shutdown()


# ---------------------------------------------------------------------------
# History and misc
# ---------------------------------------------------------------------------


def test_history_queries_and_not_found(service_factory: Callable[..., EngineService]) -> None:
    svc = service_factory()
    item_a = QueueItem(
        url="https://example.com/watch?v=a",
        title="Alpha Clip",
        uploader="Channel A",
        selector="137+140",
        merge_format="mkv",
        mode="video",
        section=Section(start=1.0, end=2.0),
    )
    item_b = QueueItem(
        url="https://example.com/watch?v=b",
        title="Beta Song",
        uploader="Channel B",
        selector="140",
        merge_format="m4a",
        mode="audio",
    )
    first_id = svc.library.record_start(item_a)
    svc.library.record_finish(
        first_id, status="done", path="/tmp/a.mkv", size=100.0, duration_s=1.5
    )
    second_id = svc.library.record_start(item_b)
    svc.library.record_finish(second_id, status="failed", error="network")

    records = svc.history_list()
    assert [record["id"] for record in records] == [second_id, first_id]
    assert records[0]["mode"] == "audio"
    assert records[1]["section"] == "1-2"
    assert records[1]["path"] == "/tmp/a.mkv"
    assert records[1]["size"] == 100.0
    assert [record["id"] for record in svc.history_list(status="done")] == [first_id]
    assert [record["id"] for record in svc.history_list(query="Alpha")] == [first_id]
    assert [record["id"] for record in svc.history_list(query="Channel B")] == [second_id]
    assert [record["id"] for record in svc.history_list(limit=1, offset=1)] == [first_id]
    assert svc.history_list(offset=10) == []

    fetched = svc.history_get(first_id)
    assert fetched["title"] == "Alpha Clip"
    assert fetched["url"] == "https://example.com/watch?v=a"
    with pytest.raises(EngineError) as excinfo:
        svc.history_get(999)
    assert excinfo.value.code == "not_found"

    stats = svc.history_stats()
    assert stats["total"] == 2
    assert stats["done"] == 1
    assert stats["failed"] == 1
    assert stats["interrupted"] == 0
    assert stats["bytes"] == 100.0
