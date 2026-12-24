"""Local IPC transport tests: Unix sockets, stream framing, and discovery."""

from __future__ import annotations

import os
import socket
import stat
import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from yoink_engine.config import AppConfig
from yoink_engine.errors import EngineError
from yoink_engine.ipc import (
    LineTooLong,
    UnixServer,
    connect_stream,
    create_server,
    default_socket_path,
)

pytestmark = pytest.mark.skipif(
    os.name == "nt",
    reason="POSIX Unix-socket transport tests (Windows pipe tests run on Windows CI)",
)


def test_default_socket_path_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert default_socket_path() == str(tmp_path / "state" / "yoink" / "engine.sock")

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    assert default_socket_path() == str(tmp_path / "run" / "yoink" / "engine.sock")

    config = AppConfig(socket_path=str(tmp_path / "cfg.sock"))
    assert default_socket_path(config) == str(tmp_path / "cfg.sock")

    # An explicit override always wins, and expands "~".
    assert default_socket_path(config, tmp_path / "override.sock") == str(
        tmp_path / "override.sock"
    )
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert default_socket_path(None, "~/explicit.sock") == str(tmp_path / "home" / "explicit.sock")

    # Blank configured values fall back to discovery.
    blank = AppConfig(socket_path="   ")
    assert default_socket_path(blank) == str(tmp_path / "run" / "yoink" / "engine.sock")


def test_unix_server_socket_permissions_and_cleanup(
    short_socket: Callable[[str], Path],
) -> None:
    path = short_socket()
    server = UnixServer(path)
    try:
        assert path.exists()
        assert stat.S_ISSOCK(path.lstat().st_mode)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert server.accept(timeout=0.05) is None
    finally:
        server.close()
    assert not path.exists()
    server.close()


def test_create_server_factory(short_socket: Callable[[str], Path]) -> None:
    path = short_socket()
    server = create_server(path)
    try:
        assert isinstance(server, UnixServer)
        assert path.exists()
    finally:
        server.close()


def test_live_socket_refuses_second_server(short_socket: Callable[[str], Path]) -> None:
    path = short_socket()
    first = UnixServer(path)
    try:
        with pytest.raises(EngineError) as excinfo:
            UnixServer(path)
        assert excinfo.value.code == "locked"
        assert excinfo.value.reason == "locked"
        assert "already listening" in excinfo.value.message
    finally:
        first.close()


def test_stale_socket_is_replaced(short_socket: Callable[[str], Path]) -> None:
    path = short_socket()
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(path))
    stale.close()
    assert path.exists()

    server = UnixServer(path)
    try:
        assert path.exists()
        assert stat.S_ISSOCK(path.lstat().st_mode)
    finally:
        server.close()


def test_non_socket_path_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "not-a-socket"
    path.write_text("hello", encoding="utf-8")
    with pytest.raises(EngineError) as excinfo:
        UnixServer(path)
    assert excinfo.value.code == "invalid_config"
    assert path.is_file()


def test_symlink_path_to_nothing_is_replaced(tmp_path: Path) -> None:
    target = tmp_path / "missing-target"
    link = tmp_path / "engine.sock"
    link.symlink_to(target)
    # A dangling symlink is not a socket, so it must be rejected rather than
    # blindly unlinked.
    with pytest.raises(EngineError) as excinfo:
        UnixServer(link)
    assert excinfo.value.code in ("invalid_config", "locked")


def test_connect_stream_failure(short_socket: Callable[[str], Path]) -> None:
    with pytest.raises(ConnectionError):
        connect_stream(short_socket("missing.sock"), timeout=0.1)


def test_stream_round_trip_framing_and_peer_uid(short_socket: Callable[[str], Path]) -> None:
    path = short_socket()
    server = UnixServer(path)
    accepted: list[object] = []
    ready = threading.Event()

    def _accept() -> None:
        stream = server.accept(timeout=2.0)
        if stream is not None:
            accepted.append(stream)
        ready.set()

    thread = threading.Thread(target=_accept, daemon=True)
    thread.start()
    client = connect_stream(path, timeout=2.0)
    thread.join(timeout=3.0)
    assert ready.is_set()
    assert accepted
    server_stream = accepted[0]
    assert hasattr(server_stream, "readline")
    try:
        client.write_line(b'{"one": 1}')
        client.write_line(b'{"two": 2}\r\n')
        assert server_stream.readline(1024, timeout=2.0) == b'{"one": 1}'  # type: ignore[union-attr]
        assert server_stream.readline(1024, timeout=2.0) == b'{"two": 2}'  # type: ignore[union-attr]

        server_stream.write_line(b"line-from-server")  # type: ignore[union-attr]
        assert client.readline(1024, timeout=2.0) == b"line-from-server"

        if hasattr(socket, "SO_PEERCRED"):
            assert client.peer_uid() == os.getuid()
            assert server_stream.peer_uid() == os.getuid()  # type: ignore[union-attr]
        else:  # pragma: no cover - platform dependent
            assert client.peer_uid() is None
    finally:
        client.close()
        server_stream.close()  # type: ignore[union-attr]
        server.close()


def test_stream_readline_timeout_and_limits(short_socket: Callable[[str], Path]) -> None:
    path = short_socket()
    server = UnixServer(path)
    accepted: list[object] = []

    def _accept() -> None:
        stream = server.accept(timeout=2.0)
        if stream is not None:
            accepted.append(stream)

    thread = threading.Thread(target=_accept, daemon=True)
    thread.start()
    client = connect_stream(path, timeout=2.0)
    thread.join(timeout=3.0)
    server_stream = accepted[0]
    try:
        with pytest.raises(TimeoutError):
            server_stream.readline(1024, timeout=0.05)  # type: ignore[union-attr]

        client.write_line(b"x" * 50)
        with pytest.raises(LineTooLong):
            server_stream.readline(10, timeout=1.0)  # type: ignore[union-attr]
    finally:
        client.close()
        server_stream.close()  # type: ignore[union-attr]
        server.close()


def test_stream_close_is_idempotent_and_writes_fail(
    short_socket: Callable[[str], Path],
) -> None:
    path = short_socket()
    server = UnixServer(path)

    def _accept() -> None:
        stream = server.accept(timeout=2.0)
        if stream is not None:
            stream.close()
            stream.close()

    thread = threading.Thread(target=_accept, daemon=True)
    thread.start()
    client = connect_stream(path, timeout=2.0)
    thread.join(timeout=3.0)
    try:
        client.close()
        client.close()
        with pytest.raises(OSError):
            client.write_line(b"after close")
    finally:
        server.close()


def test_accept_after_close_returns_none(short_socket: Callable[[str], Path]) -> None:
    server = UnixServer(short_socket())
    server.close()
    assert server.accept(timeout=0.05) is None
