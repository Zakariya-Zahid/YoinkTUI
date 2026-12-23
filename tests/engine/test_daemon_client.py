"""Daemon, client SDK, raw protocol, and bounded-session tests."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from yoink_engine import __version__
from yoink_engine.client import EmbeddedEngineClient, RemoteEngineClient
from yoink_engine.config import AppConfig
from yoink_engine.daemon import ClientSession, EngineDaemon
from yoink_engine.errors import EngineError
from yoink_engine.ipc import Stream, connect_stream
from yoink_engine.library import LibraryStore
from yoink_engine.protocol import (
    MAX_LINE_BYTES,
    PROTOCOL_VERSION,
    encode_message,
    event_envelope,
    ok_response,
    parse_line,
)
from yoink_engine.queue import QueueStore
from yoink_engine.ytdlp import ProgressEvent

pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="POSIX socket integration tests (Windows pipe tests run on Windows CI)"
)


def wait_until(predicate: Any, *, timeout: float = 5.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def _request(
    method: str,
    params: dict[str, Any] | None = None,
    *,
    request_id: str = "req-1",
    version: int = PROTOCOL_VERSION,
) -> dict[str, Any]:
    return {
        "v": version,
        "id": request_id,
        "method": method,
        "params": {} if params is None else params,
    }


def _raw_call(stream: Stream, request: dict[str, Any], *, timeout: float = 3.0) -> dict[str, Any]:
    stream.write_line(encode_message(request), timeout=timeout)
    line = stream.readline(MAX_LINE_BYTES, timeout=timeout)
    assert line is not None, "daemon closed the connection unexpectedly"
    return parse_line(line)


def _read_message(stream: Stream, *, timeout: float = 3.0) -> dict[str, Any]:
    line = stream.readline(MAX_LINE_BYTES, timeout=timeout)
    assert line is not None
    return parse_line(line)


# ---------------------------------------------------------------------------
# Remote client happy paths
# ---------------------------------------------------------------------------


def test_remote_client_handshake_status_and_snapshot(daemon_factory: Any) -> None:
    daemon, endpoint, _svc = daemon_factory()
    client = RemoteEngineClient(endpoint, timeout=5, client_id="tester")
    try:
        hello = client.start()
        assert hello["protocol_version"] == PROTOCOL_VERSION
        assert hello["engine_version"] == __version__
        assert hello["daemon"]["socket"] == endpoint
        assert hello["daemon"]["pid"] == os.getpid()
        assert hello["client"] == {"id": "tester", "subscribed": True}
        assert hello["capabilities"]["max_concurrent_downloads"] == 1
        assert "pause_resume" in hello["capabilities"]
        assert hello["capabilities"]["limits"]["max_line_bytes"] == MAX_LINE_BYTES
        assert client.hello_info == hello
        assert client.start() == hello

        status = client.status()
        assert status["protocol_version"] == PROTOCOL_VERSION
        assert status["queue_count"] == 0
        assert status["shutdown_requested"] is False
        assert status["history"]["total"] == 0
        assert status["daemon"]["socket"] == endpoint

        snap = client.snapshot()
        assert snap["protocol_version"] == PROTOCOL_VERSION
        assert snap["engine_version"] == __version__
        assert snap["queue"] == []
        assert snap["active"] == []
        assert isinstance(snap["event_seq"], int)
        assert snap["stats"]["total"] == 0
    finally:
        client.close()

    with pytest.raises(EngineError) as excinfo:
        client.snapshot()
    assert excinfo.value.code == "daemon_unavailable"
    client.close()  # idempotent


def test_remote_client_context_manager(daemon_factory: Any) -> None:
    _daemon, endpoint, _svc = daemon_factory()
    with RemoteEngineClient(endpoint, timeout=5) as client:
        assert client.hello_info["protocol_version"] == PROTOCOL_VERSION
        assert client.queue_list() == []
    with pytest.raises(EngineError):
        client.status()


def test_remote_client_missing_daemon(tmp_path: Path) -> None:
    client = RemoteEngineClient(tmp_path / "missing.sock", timeout=1)
    with pytest.raises(EngineError) as excinfo:
        client.start()
    assert excinfo.value.code == "daemon_unavailable"
    assert excinfo.value.reason == "daemon_unavailable"
    client.close()


def test_remote_client_queue_download_events_and_history(
    daemon_factory: Any, service_factory: Any
) -> None:
    gate = threading.Event()
    download = make_download_events(gate)
    svc = service_factory(download_func=download)
    _daemon, endpoint, _ = daemon_factory(service=svc, config=svc.config)
    client = RemoteEngineClient(endpoint, timeout=5)
    client.start()
    seen: list[dict[str, Any]] = []
    seen_lock = threading.Lock()

    def listener(envelope: dict[str, Any]) -> None:
        with seen_lock:
            seen.append(envelope)

    client.add_event_listener(listener)
    try:
        probed = client.probe("https://example.com/watch?v=abc")
        assert probed["title"] == "Test Video"
        assert probed["uploader"] == "Test Channel"
        assert len(probed["video_formats"]) == 1
        playlist = client.probe("https://example.com/playlist", playlist=True, playlist_items="2")
        assert playlist["title"] == "Playlist"
        assert [entry["id"] for entry in playlist["entries"]] == ["2"]

        item = client.enqueue(
            "https://example.com/watch?v=abc",
            mode="audio",
            title="Custom",
        )
        item_id = item["id"]
        assert "extra_args" not in item
        assert item["mode"] == "audio"
        assert item["title"] == "Custom"
        assert item["out_template"].startswith(str(svc.config.download_dir))
        assert wait_until(lambda: client.queue_get(item_id)["status"] == "running")
        assert wait_until(
            lambda: {event.get("event") for event in list(seen)} >= {"queued", "started"}
        )

        gate.set()
        result = client.wait_for_item(item_id, timeout=5)
        assert result["status"] == "done"
        assert (result.get("path") or result.get("output_path")) == "/tmp/out.mp4"
        assert wait_until(lambda: "done" in {event.get("event") for event in list(seen)})

        with seen_lock:
            snapshot = list(seen)
        names = [event.get("event") for event in snapshot]
        assert "progress" in names
        assert "postprocess" in names
        seqs = [event["seq"] for event in snapshot if isinstance(event.get("seq"), int)]
        assert seqs == sorted(seqs)
        assert all(event["v"] == PROTOCOL_VERSION for event in snapshot)
        progress = next(
            event
            for event in snapshot
            if event["event"] == "progress" and "downloaded" in event["data"]
        )
        assert progress["data"]["downloaded"] == 512
        assert progress["data"]["total"] == 1024
        assert progress["data"]["progress"]["status"] == "downloading"

        queue = client.queue_list()
        assert [queued["id"] for queued in queue] == [item_id]
        assert queue[0]["status"] == "done"
        assert "extra_args" not in queue[0]

        history = client.history_list()
        assert len(history) == 1
        record = history[0]
        assert record["status"] == "done"
        assert record["path"] == "/tmp/out.mp4"
        assert record["title"] == "Custom"
        assert client.history_get(record["id"])["url"] == "https://example.com/watch?v=abc"
        assert client.history_list(status="failed") == []
        assert client.history_list(query="Custom")[0]["id"] == record["id"]
        assert client.history_list(limit=1, offset=0)[0]["id"] == record["id"]
        assert client.history_list(offset=5) == []
        stats = client.history_stats()
        assert stats["total"] == 1
        assert stats["done"] == 1
        assert stats["failed"] == 0

        with pytest.raises(EngineError) as excinfo:
            client.history_get(999)
        assert excinfo.value.code == "not_found"
        with pytest.raises(EngineError) as excinfo:
            client.enqueue("ftp://example.com/v")
        assert excinfo.value.code == "invalid_params"
        with pytest.raises(EngineError) as excinfo:
            client.enqueue("https://example.com/v", mode="invalid")
        assert excinfo.value.code == "invalid_params"
        with pytest.raises(EngineError) as excinfo:
            client.queue_get("doesnotexist")
        assert excinfo.value.code == "not_found"

        assert client.remove(item_id) == {"id": item_id, "removed": True}
        assert client.queue_list() == []
        with pytest.raises(EngineError) as excinfo:
            client.queue_get(item_id)
        assert excinfo.value.code == "not_found"
    finally:
        gate.set()
        client.close()


def make_download_events(gate: threading.Event) -> Any:
    def _download(url: str, **kwargs: Any) -> Any:
        control = kwargs.get("control")
        while not gate.wait(0.02):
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
        yield ProgressEvent(kind="postprocess", section="Merge", filename="/tmp/out.mp4")
        yield ProgressEvent(kind="done", filename="/tmp/out.mp4")

    return _download


# ---------------------------------------------------------------------------
# Controls, retries, reconnect, and disconnect semantics
# ---------------------------------------------------------------------------


def test_remote_client_controls_cancel_remove(daemon_factory: Any, service_factory: Any) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download_events(gate))
    _daemon, endpoint, _ = daemon_factory(service=svc, config=svc.config)
    client = RemoteEngineClient(endpoint, timeout=5)
    client.start()
    seen: list[dict[str, Any]] = []
    client.add_event_listener(seen.append)
    try:
        first = client.enqueue("https://example.com/watch?v=1", title="One")
        first_id = first["id"]
        assert wait_until(lambda: client.queue_get(first_id)["status"] == "running")
        second = client.enqueue("https://example.com/watch?v=2", title="Two")
        second_id = second["id"]
        assert wait_until(lambda: client.queue_get(second_id)["status"] == "pending")

        paused = client.pause(first_id)
        assert paused["paused"] is True
        assert client.queue_get(first_id)["paused"] is True
        assert client.pause(first_id)["paused"] is True
        assert client.resume(first_id)["paused"] is False
        assert client.resume(first_id)["paused"] is False
        with pytest.raises(EngineError) as excinfo:
            client.pause(second_id)
        assert excinfo.value.code == "invalid_state"

        assert client.remove(second_id) == {"id": second_id, "removed": True}
        assert [queued["id"] for queued in client.queue_list()] == [first_id]

        assert client.remove(first_id) == {"id": first_id, "removed": True}
        with pytest.raises(EngineError) as excinfo:
            client.queue_get(first_id)
        assert excinfo.value.code == "not_found"
        assert wait_until(
            lambda: any(
                event.get("event") == "cancelled"
                and (event.get("data") or {}).get("id") == first_id
                and (event.get("data") or {}).get("removed") is True
                for event in list(seen)
            )
        )
        assert wait_until(
            lambda: [
                record
                for record in client.history_list()
                if record["title"] == "One" and record["status"] == "cancelled"
            ]
        )
        assert client.queue_list() == []
    finally:
        gate.set()
        client.close()


def test_remote_client_cancel_running_and_retry(daemon_factory: Any, service_factory: Any) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download_events(gate))
    _daemon, endpoint, _ = daemon_factory(service=svc, config=svc.config)
    client = RemoteEngineClient(endpoint, timeout=5)
    client.start()
    try:
        item = client.enqueue("https://example.com/watch?v=cancel", title="Cancel Me")
        item_id = item["id"]
        assert wait_until(lambda: client.queue_get(item_id)["status"] == "running")
        cancelled = client.cancel(item_id)
        assert cancelled["status"] == "cancelled"
        history = client.history_list(status="cancelled")
        assert len(history) == 1
        assert history[0]["title"] == "Cancel Me"
        retried = client.retry(item_id)
        assert retried["status"] in ("pending", "running")
        assert wait_until(lambda: client.queue_get(item_id)["status"] == "running")
        gate.set()
        done = client.wait_for_item(item_id, timeout=5)
        assert done["status"] == "done"
        stats = client.history_stats()
        assert stats["total"] == 2
        assert stats["done"] == 1
        assert stats["failed"] == 0
    finally:
        gate.set()
        client.close()


def test_remote_client_retry_wait_for_item_ignores_stale_event(
    daemon_factory: Any, service_factory: Any
) -> None:
    gate2 = threading.Event()
    attempts = {"count": 0}
    lock = threading.Lock()

    def flaky(url: str, **kwargs: Any) -> Any:
        with lock:
            attempts["count"] += 1
            attempt = attempts["count"]
        control = kwargs.get("control")
        if attempt == 1:
            yield ProgressEvent(kind="error", text="network timeout")
            return
        while not gate2.wait(0.02):
            if control is not None and control.cancelled:
                yield ProgressEvent(kind="error", text="Cancelled")
                return
        yield ProgressEvent(kind="download", status="downloading", downloaded=10, total=20)
        yield ProgressEvent(kind="done", filename="/tmp/retried.mp4")

    svc = service_factory(download_func=flaky)
    _daemon, endpoint, _ = daemon_factory(service=svc, config=svc.config)
    client = RemoteEngineClient(endpoint, timeout=5)
    client.start()
    try:
        item = client.enqueue("https://example.com/watch?v=flaky", title="Flaky")
        item_id = item["id"]
        failed = client.wait_for_item(item_id, timeout=5)
        assert failed["status"] == "failed"
        assert failed.get("reason") == "network"
        assert "timeout" in (failed.get("error") or "")

        retried = client.retry(item_id)
        assert retried["status"] in ("pending", "running")
        assert wait_until(lambda: client.queue_get(item_id)["status"] == "running")

        outcome: dict[str, Any] = {}

        def _wait() -> None:
            try:
                outcome["data"] = client.wait_for_item(item_id, timeout=5)
            except BaseException as exc:  # noqa: BLE001
                outcome["error"] = exc

        thread = threading.Thread(target=_wait, daemon=True)
        thread.start()
        time.sleep(0.2)
        assert thread.is_alive(), "stale failed event satisfied the retried wait"
        gate2.set()
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert "error" not in outcome
        assert outcome["data"]["status"] == "done"
        assert (
            outcome["data"].get("path") or outcome["data"].get("output_path")
        ) == "/tmp/retried.mp4"
        stats = client.history_stats()
        assert stats["total"] == 2
        assert stats["failed"] == 1
        assert stats["done"] == 1

        with pytest.raises(EngineError) as excinfo:
            client.retry(item_id)
        assert excinfo.value.code == "invalid_state"
        assert client.cancel(item_id)["status"] == "done"
        assert client.remove(item_id) == {"id": item_id, "removed": True}
    finally:
        gate2.set()
        client.close()


def test_remote_client_reconnect_resync(daemon_factory: Any, service_factory: Any) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download_events(gate))
    _daemon, endpoint, _ = daemon_factory(service=svc, config=svc.config)
    client = RemoteEngineClient(endpoint, timeout=5, client_id="reconnector")
    client.start()
    try:
        item = client.enqueue("https://example.com/watch?v=reconnect", title="Reconnect Me")
        item_id = item["id"]
        assert wait_until(lambda: client.queue_get(item_id)["status"] == "running")
        first_hello = client.hello_info
        hello = client.reconnect()
        assert hello["protocol_version"] == PROTOCOL_VERSION
        assert hello["client"]["id"] == "reconnector"
        assert client.hello_info == hello
        assert first_hello["daemon"]["started_at"] == hello["daemon"]["started_at"]

        resynced = client.resync()
        assert [queued["id"] for queued in resynced["snapshot"]["queue"]] == [item_id]
        assert resynced["snapshot"]["queue"][0]["status"] == "running"
        assert [record["status"] for record in resynced["history"]] == ["running"]
        assert resynced["stats"]["total"] == 1

        seen: list[dict[str, Any]] = []
        client.add_event_listener(seen.append)
        gate.set()
        result = client.wait_for_item(item_id, timeout=5)
        assert result["status"] == "done"
        assert wait_until(lambda: any(event.get("event") == "done" for event in list(seen)))
    finally:
        gate.set()
        client.close()


def test_remote_client_disconnect_notified_once(daemon_factory: Any) -> None:
    daemon, endpoint, _svc = daemon_factory()
    client = RemoteEngineClient(endpoint, timeout=5)
    count = {"n": 0}
    lock = threading.Lock()

    def on_disconnect() -> None:
        with lock:
            count["n"] += 1

    client.add_disconnect_listener(on_disconnect)
    client.start()
    try:
        daemon.stop(timeout=5)
        assert wait_until(lambda: count["n"] >= 1, timeout=3)
        time.sleep(0.1)
        assert count["n"] == 1
        client.close()
        time.sleep(0.05)
        assert count["n"] == 1
        with pytest.raises(EngineError) as excinfo:
            client.status()
        assert excinfo.value.code in ("daemon_unavailable", "connection_closed")
    finally:
        client.close()


def test_remote_client_wait_for_item_timeout_and_unknown(
    daemon_factory: Any, service_factory: Any
) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download_events(gate))
    _daemon, endpoint, _ = daemon_factory(service=svc, config=svc.config)
    client = RemoteEngineClient(endpoint, timeout=5)
    client.start()
    try:
        with pytest.raises(EngineError) as excinfo:
            client.wait_for_item("missing-id", timeout=0.5)
        assert excinfo.value.code == "not_found"

        item = client.enqueue("https://example.com/watch?v=slow", title="Slow")
        item_id = item["id"]
        assert wait_until(lambda: client.queue_get(item_id)["status"] == "running")
        with pytest.raises(EngineError) as excinfo:
            client.wait_for_item(item_id, timeout=0.2)
        assert excinfo.value.code == "timeout"
        assert excinfo.value.reason == "timeout"
    finally:
        gate.set()
        client.close()


# ---------------------------------------------------------------------------
# Embedded client semantics
# ---------------------------------------------------------------------------


def test_embedded_client_shared_service_not_closed(service_factory: Any) -> None:
    svc = service_factory()
    svc.start()
    client = EmbeddedEngineClient(service=svc)
    hello = client.start()
    assert hello["transport"] == "embedded"
    assert hello["protocol_version"] == PROTOCOL_VERSION
    assert client.status()["queue_count"] == 0
    assert client.snapshot()["queue"] == []
    assert client.history_stats()["total"] == 0

    seen: list[dict[str, Any]] = []
    client.add_event_listener(seen.append)
    item = client.enqueue("https://example.com/watch?v=embedded", title="Embedded")
    result = client.wait_for_item(item["id"], timeout=5)
    assert result["status"] == "done"
    assert wait_until(lambda: any(event.get("event") == "done" for event in list(seen)))

    client.close()
    assert svc.started is True
    assert svc.queue_get(item["id"])["status"] == "done"
    svc.close()
    assert svc.started is False


def test_embedded_client_owned_service_lifecycle(tmp_path: Path) -> None:
    config = AppConfig(download_dir=tmp_path / "downloads")
    client = EmbeddedEngineClient(config=config)
    with client:
        assert client.service.started is True
        assert client.start()["transport"] == "embedded"
        assert client.status()["queue_count"] == 0
        assert client.queue_list() == []
        assert client.history_list() == []
    assert client.service.started is False
    with pytest.raises(EngineError) as excinfo:
        client.snapshot()
    assert excinfo.value.code == "invalid_state"
    client.close()

    second = EmbeddedEngineClient(config=config)
    second.start()
    try:
        result = second.call("daemon.shutdown")
        assert result == {"shutting_down": True}
        assert second.service.started is False
    finally:
        second.close()


# ---------------------------------------------------------------------------
# Raw protocol, limits, and bounded client sessions
# ---------------------------------------------------------------------------


def test_daemon_raw_protocol_errors_and_handshake(daemon_factory: Any) -> None:
    _daemon, endpoint, _svc = daemon_factory()
    stream = connect_stream(endpoint, timeout=3)
    try:
        stream.write_line(b"{not json")
        response = _read_message(stream)
        assert response["ok"] is False
        assert response["id"] is None
        assert response["error"]["code"] == "invalid_json"

        stream.write_line(b"[1, 2, 3]")
        response = _read_message(stream)
        assert response["error"]["code"] == "invalid_request"

        response = _raw_call(stream, _request("queue.list", request_id="q1"))
        assert response["id"] == "q1"
        assert response["error"]["code"] == "handshake_required"

        hello = _raw_call(
            stream,
            _request(
                "hello",
                {"client_id": "raw", "subscribe": True},
                request_id="h1",
            ),
        )
        assert hello["ok"] is True
        assert hello["result"]["client"] == {"id": "raw", "subscribed": True}

        response = _raw_call(
            stream,
            _request(
                "queue.enqueue",
                {"url": "https://example.com/v", "extra_args": ["--exec", "x"]},
                request_id="e1",
            ),
        )
        assert response["error"]["code"] == "forbidden"
        assert "not allowed" in response["error"]["message"]

        response = _raw_call(
            stream,
            _request(
                "queue.enqueue",
                {"url": "https://example.com/v", "output_dir": "/tmp"},
                request_id="e2",
            ),
        )
        assert response["error"]["code"] == "forbidden"

        response = _raw_call(
            stream,
            _request(
                "queue.enqueue",
                {"url": "file:///etc/passwd"},
                request_id="e3",
            ),
        )
        assert response["error"]["code"] == "invalid_params"

        response = _raw_call(
            stream,
            _request("token=supersecret", request_id="u1"),
        )
        assert response["error"]["code"] == "method_not_found"
        assert "supersecret" not in response["error"]["message"]
        assert "[redacted]" in response["error"]["message"]

        response = _raw_call(stream, _request("queue.list", request_id="q2"))
        assert response["ok"] is True
        assert response["result"] == {"items": []}

        response = _raw_call(
            stream,
            {"id": "v0", "method": "hello", "params": {}},
        )
        assert response["error"]["reason"] == "unsupported_version"
        assert stream.readline(MAX_LINE_BYTES, timeout=1.0) is None
    finally:
        stream.close()


def test_daemon_unsupported_version_closes_connection(daemon_factory: Any) -> None:
    _daemon, endpoint, _svc = daemon_factory()
    stream = connect_stream(endpoint, timeout=3)
    try:
        response = _raw_call(
            stream,
            _request("hello", request_id="v999", version=999),
        )
        assert response["id"] == "v999"
        assert response["error"]["code"] == "unsupported_version"
        assert response["error"]["reason"] == "unsupported_version"
        assert stream.readline(MAX_LINE_BYTES, timeout=1.0) is None
    finally:
        stream.close()


def test_daemon_oversized_message(daemon_factory: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("yoink_engine.daemon.MAX_LINE_BYTES", 512)
    _daemon, endpoint, _svc = daemon_factory()
    stream = connect_stream(endpoint, timeout=3)
    try:
        stream.write_line(b"x" * 1024)
        response = _read_message(stream, timeout=3)
        assert response["ok"] is False
        assert response["id"] is None
        assert response["error"]["code"] == "message_too_large"
        assert stream.readline(MAX_LINE_BYTES, timeout=1.0) is None
    finally:
        stream.close()


def test_daemon_max_clients_busy(daemon_factory: Any) -> None:
    _daemon, endpoint, _svc = daemon_factory(max_clients=1)
    first = connect_stream(endpoint, timeout=3)
    second: Stream | None = None
    try:
        hello = _raw_call(first, _request("hello", request_id="h1"))
        assert hello["ok"] is True
        second = connect_stream(endpoint, timeout=3)
        busy = _read_message(second, timeout=3)
        assert busy["ok"] is False
        assert busy["id"] is None
        assert busy["error"]["code"] == "busy"
        assert second.readline(MAX_LINE_BYTES, timeout=2.0) is None

        response = _raw_call(first, _request("queue.list", request_id="q1"))
        assert response["ok"] is True
    finally:
        if second is not None:
            second.close()
        first.close()


def test_daemon_idle_timeout_closes_client(daemon_factory: Any) -> None:
    _daemon, endpoint, _svc = daemon_factory(idle_timeout=0.05)
    stream = connect_stream(endpoint, timeout=3)
    try:
        assert stream.readline(MAX_LINE_BYTES, timeout=3.0) is None
    finally:
        stream.close()


def test_daemon_subscribe_false_receives_no_events(
    daemon_factory: Any, service_factory: Any
) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download_events(gate))
    _daemon, endpoint, _ = daemon_factory(service=svc, config=svc.config)
    stream = connect_stream(endpoint, timeout=3)
    try:
        hello = _raw_call(
            stream,
            _request("hello", {"subscribe": False}, request_id="h"),
        )
        assert hello["result"]["client"]["subscribed"] is False
        response = _raw_call(
            stream,
            _request(
                "queue.enqueue",
                {"url": "https://example.com/watch?v=abc"},
                request_id="e",
            ),
        )
        assert response["ok"] is True
        item_id = response["result"]["id"]
        assert wait_until(lambda: svc.queue_get(item_id)["status"] == "running")
        with pytest.raises(TimeoutError):
            stream.readline(MAX_LINE_BYTES, timeout=0.2)
        gate.set()
        assert wait_until(lambda: svc.queue_get(item_id)["status"] == "done")
        with pytest.raises(TimeoutError):
            stream.readline(MAX_LINE_BYTES, timeout=0.2)
        response = _raw_call(stream, _request("snapshot", request_id="s"))
        assert response["ok"] is True
        assert response["result"]["queue"][0]["status"] == "done"
    finally:
        gate.set()
        stream.close()


def test_daemon_shutdown_method_stops_cleanly(daemon_factory: Any, service_factory: Any) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download_events(gate))
    daemon, endpoint, _ = daemon_factory(service=svc, config=svc.config)
    client = RemoteEngineClient(endpoint, timeout=5)
    client.start()
    try:
        item = client.enqueue("https://example.com/watch?v=shutdown", title="Shutdown Item")
        assert wait_until(lambda: client.queue_get(item["id"])["status"] == "running")
        assert client.shutdown_daemon() == {"shutting_down": True}
        assert wait_until(lambda: not svc.started, timeout=5)
        assert wait_until(lambda: not Path(endpoint).exists(), timeout=5)
        assert wait_until(
            lambda: daemon._serve_thread is not None and not daemon._serve_thread.is_alive(),
            timeout=5,
        )
        queue = svc.queue_list()
        assert queue and queue[0]["status"] == "interrupted"
        assert queue[0]["error"] == "Interrupted by shutdown"
        persisted_queue = QueueStore(svc.queue_store.path).load()
        assert persisted_queue.items[0].status == "interrupted"
        store = LibraryStore(svc.library.path)
        try:
            records = store.list_records()
        finally:
            store.close()
        assert records and records[0].status == "interrupted"
    finally:
        gate.set()
        client.close()


def test_daemon_refuses_duplicate_socket(daemon_factory: Any, service_factory: Any) -> None:
    _daemon, endpoint, _svc = daemon_factory()
    other = service_factory()
    second = EngineDaemon(other.config, socket_path=endpoint, service=other)
    with pytest.raises(EngineError) as excinfo:
        second.start_background(timeout=2)
    assert excinfo.value.code == "locked"
    assert other.started is False


def test_client_session_coalesces_progress_and_preserves_lifecycle() -> None:
    class BlockingStream(Stream):
        def __init__(self) -> None:
            self.entered = threading.Event()
            self.release = threading.Event()
            self.lines: list[bytes] = []
            self.closed = False
            self._lock = threading.Lock()
            self._blocked = False

        def readline(self, max_bytes: int, timeout: float | None = None) -> bytes | None:
            return None

        def write_line(self, data: bytes, timeout: float | None = None) -> None:
            if not self._blocked:
                self._blocked = True
                self.entered.set()
                self.release.wait(timeout=2.0)
            with self._lock:
                self.lines.append(data)

        def close(self) -> None:
            self.closed = True

    stream = BlockingStream()
    session = ClientSession(stream, max_events=3)
    try:
        session.subscribed = True
        session.enqueue_event(event_envelope("queued", {"id": "a"}, seq=1))
        assert stream.entered.wait(timeout=2.0)
        session.enqueue_event(event_envelope("progress", {"id": "a"}, seq=2))
        session.enqueue_event(event_envelope("progress", {"id": "a"}, seq=3))
        session.enqueue_event(event_envelope("progress", {"id": "b"}, seq=4))
        session.enqueue_event(event_envelope("progress", {"id": "a"}, seq=5))
        session.enqueue_event(event_envelope("done", {"id": "a"}, seq=6))
        session.enqueue_event(event_envelope("failed", {"id": "b"}, seq=7))
        session.enqueue_event(event_envelope("progress", {"id": "c"}, seq=8))
        assert [event["seq"] for event in list(session._events)] == [6, 7, 8]
        stream.release.set()
        assert wait_until(lambda: len(stream.lines) >= 4, timeout=3)
        session.close()
        parsed = [json.loads(line) for line in stream.lines]
        assert [message["seq"] for message in parsed] == [1, 6, 7, 8]
        assert [message["event"] for message in parsed] == [
            "queued",
            "done",
            "failed",
            "progress",
        ]
    finally:
        stream.release.set()
        session.close()


def test_client_session_ignores_events_when_unsubscribed_or_closed() -> None:
    class NullStream(Stream):
        def __init__(self) -> None:
            self.closed = False

        def readline(self, max_bytes: int, timeout: float | None = None) -> bytes | None:
            return None

        def write_line(self, data: bytes, timeout: float | None = None) -> None:
            return None

        def close(self) -> None:
            self.closed = True

    stream = NullStream()
    session = ClientSession(stream)
    try:
        session.enqueue_event(event_envelope("queued", {"id": "x"}, seq=1))
        assert list(session._events) == []
        session.subscribed = True
        session.close()
        session.enqueue_event(event_envelope("queued", {"id": "x"}, seq=2))
        assert list(session._events) == []
        assert session.send(ok_response("x", {})) is False
    finally:
        session.close()
