"""Windows named-pipe transport and daemon integration tests."""

from __future__ import annotations

import os
import threading
import uuid
from typing import Any

import pytest
from engine_test_helpers import make_config, make_download, make_service
from yoink_engine.client import RemoteEngineClient
from yoink_engine.daemon import EngineDaemon
from yoink_engine.ipc import (
    LineTooLong,
    connect_stream,
    create_server,
    default_socket_path,
)
from yoink_engine.protocol import PROTOCOL_VERSION

pytestmark = pytest.mark.skipif(
    os.name != "nt", reason="Windows named-pipe transport tests (Unix socket tests run on POSIX)"
)


def _pipe(label: str) -> str:
    return rf"\\.\pipe\yoink-test-{label}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


def test_default_socket_path_is_user_scoped_pipe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YOINK_SOCKET", raising=False)
    value = default_socket_path()
    assert value.startswith(r"\\.\pipe\yoink-")
    assert "\\" not in value[len(r"\\.\pipe\yoink-") :]
    assert default_socket_path(None, "custom-pipe") == r"\\.\pipe\custom-pipe"
    full = _pipe("explicit")
    assert default_socket_path(None, full) == full


def test_named_pipe_stream_round_trip_and_limits() -> None:
    path = _pipe("stream")
    server = create_server(path)
    accepted: list[Any] = []
    ready = threading.Event()

    def _accept() -> None:
        stream = server.accept(timeout=5.0)
        if stream is not None:
            accepted.append(stream)
        ready.set()

    thread = threading.Thread(target=_accept, daemon=True)
    thread.start()
    client = connect_stream(path, timeout=5.0)
    thread.join(timeout=6.0)
    assert ready.is_set()
    assert accepted
    server_stream = accepted[0]
    try:
        client.write_line(b'{"one": 1}')
        client.write_line(b'{"two": 2}\r\n')
        assert server_stream.readline(1024, timeout=2.0) == b'{"one": 1}'
        assert server_stream.readline(1024, timeout=2.0) == b'{"two": 2}'

        server_stream.write_line(b"line-from-server")
        assert client.readline(1024, timeout=2.0) == b"line-from-server"
        assert client.peer_uid() is None

        client.write_line(b"x" * 50)
        with pytest.raises(LineTooLong):
            server_stream.readline(10, timeout=2.0)
    finally:
        client.close()
        server_stream.close()
        server.close()
        client.close()


def test_named_pipe_daemon_client_commands(tmp_path: Any) -> None:
    path = _pipe("daemon")
    cfg = make_config(tmp_path)
    svc = make_service(tmp_path, config=cfg, download_func=make_download())
    daemon = EngineDaemon(cfg, socket_path=path, service=svc)
    daemon.start_background()
    try:
        with RemoteEngineClient(path, timeout=5.0, client_id="windows-test") as client:
            hello = client.hello_info
            assert hello["protocol_version"] == PROTOCOL_VERSION
            assert hello["daemon"]["socket"] == path
            assert client.queue_list() == []
            item = client.enqueue("https://example.com/watch?v=win")
            assert item["status"] in ("pending", "running", "done")
            assert client.history_list() is not None
            assert client.status()["daemon"]["socket"] == path
    finally:
        daemon.stop(timeout=5.0)
