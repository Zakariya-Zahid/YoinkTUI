"""Shared fixtures for engine tests."""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from engine_test_helpers import (  # noqa: F401
    make_config,
    make_download,
    make_media_info,
    make_service,
    seed_legacy_stores,
)
from yoink_engine.config import AppConfig
from yoink_engine.daemon import EngineDaemon
from yoink_engine.service import EngineService


@pytest.fixture(autouse=True)
def isolated_engine_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate all engine paths and environment variables from the host."""
    for name in list(os.environ):
        if name.startswith(("YOINK_", "YOINKTUI_")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    return tmp_path


@pytest.fixture
def service_factory(tmp_path: Path) -> Callable[..., EngineService]:
    return lambda **kwargs: make_service(tmp_path, **kwargs)


@pytest.fixture
def short_socket() -> Iterator[Callable[[str], Path]]:
    """Return short POSIX socket paths.

    macOS limits ``AF_UNIX`` paths to roughly 103 bytes, while pytest's
    ``tmp_path`` can easily exceed that for nested test names.
    """
    base = Path(tempfile.mkdtemp(prefix="yoink-", dir="/tmp" if os.name != "nt" else None))

    def _path(name: str = "engine.sock") -> Path:
        return base / name

    try:
        yield _path
    finally:
        shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def daemon_factory(
    tmp_path: Path,
    short_socket: Callable[[str], Path],
) -> Iterator[Callable[..., tuple[EngineDaemon, str, EngineService]]]:
    daemons: list[EngineDaemon] = []

    def _start(
        *,
        service: EngineService | None = None,
        config: AppConfig | None = None,
        socket_path: str | Path | None = None,
        **daemon_kwargs: Any,
    ) -> tuple[EngineDaemon, str, EngineService]:
        cfg = config or make_config(tmp_path)
        svc = service or make_service(tmp_path, config=cfg)
        if socket_path is not None:
            endpoint: str | Path = socket_path
        elif os.name == "nt":
            endpoint = rf"\\.\pipe\yoink-test-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        else:
            endpoint = short_socket()
        daemon = EngineDaemon(
            cfg,
            socket_path=endpoint,
            service=svc,
            **daemon_kwargs,
        )
        daemon.start_background()
        daemons.append(daemon)
        return daemon, str(endpoint), svc

    yield _start
    for daemon in daemons:
        daemon.stop(timeout=5.0)
