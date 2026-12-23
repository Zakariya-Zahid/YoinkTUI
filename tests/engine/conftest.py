"""Shared fixtures and fakes for engine tests."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from yoink_engine.config import AppConfig
from yoink_engine.daemon import EngineDaemon
from yoink_engine.library import LibraryStore
from yoink_engine.models import FormatInfo, MediaInfo
from yoink_engine.queue import QueueStore
from yoink_engine.service import EngineService
from yoink_engine.ytdlp import (
    DownloadControl,
    PlaylistEntry,
    PlaylistInfo,
    ProgressEvent,
)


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


@pytest.fixture
def service_factory(tmp_path: Path) -> Callable[..., EngineService]:
    return lambda **kwargs: make_service(tmp_path, **kwargs)


@pytest.fixture
def daemon_factory(
    tmp_path: Path,
) -> Iterator[Callable[..., tuple[EngineDaemon, str, EngineService]]]:
    daemons: list[EngineDaemon] = []

    def _start(
        *,
        service: EngineService | None = None,
        config: AppConfig | None = None,
        socket_path: Path | None = None,
        **daemon_kwargs: Any,
    ) -> tuple[EngineDaemon, str, EngineService]:
        cfg = config or make_config(tmp_path)
        svc = service or make_service(tmp_path, config=cfg)
        endpoint = socket_path or (tmp_path / "engine.sock")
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
    from yoink_engine.queue import QueueItem

    item = QueueItem(
        id="legacy000001",
        url="https://example.com/watch?v=legacy",
        title="Legacy Item",
        uploader="Old Channel",
    )
    store.record_start(item)
    store.close()
    return queue_path, db_path
