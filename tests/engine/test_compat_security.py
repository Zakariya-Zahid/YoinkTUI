"""Compatibility, packaging boundaries, lock coexistence, and process security tests."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

import pytest
from engine_test_helpers import make_config, make_media_info, seed_legacy_stores
from yoink_engine import process
from yoink_engine.config import ConfigError
from yoink_engine.daemon import ClientSession
from yoink_engine.errors import EngineError
from yoink_engine.ipc import Stream
from yoink_engine.locks import (
    StoreLock,
    StoreLocked,
    default_lock_path,
    engine_lock_is_held,
    lock_holder,
)
from yoink_engine.protocol import PROTOCOL_VERSION, event_envelope, validate_params
from yoink_engine.queue import QueueStore as EngineQueueStore
from yoink_engine.service import EngineService

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_SRC = REPO_ROOT / "packages" / "engine" / "src" / "yoink_engine"


# ---------------------------------------------------------------------------
# Compatibility shims and v1 stores
# ---------------------------------------------------------------------------


def test_backend_shims_export_engine_modules() -> None:
    import yoink_engine.config as engine_config
    import yoink_engine.errors as engine_errors
    import yoink_engine.library as engine_library
    import yoink_engine.models as engine_models
    import yoink_engine.presets as engine_presets
    import yoink_engine.queue as engine_queue
    import yoink_engine.ytdlp as engine_ytdlp

    import yoinktui.backend as legacy_backend
    import yoinktui.backend.config as legacy_config
    import yoinktui.backend.errors as legacy_errors
    import yoinktui.backend.library as legacy_library
    import yoinktui.backend.models as legacy_models
    import yoinktui.backend.presets as legacy_presets
    import yoinktui.backend.queue as legacy_queue
    import yoinktui.backend.ytdlp as legacy_ytdlp

    assert legacy_config is engine_config
    assert legacy_errors is engine_errors
    assert legacy_library is engine_library
    assert legacy_models is engine_models
    assert legacy_presets is engine_presets
    assert legacy_queue is engine_queue
    assert legacy_ytdlp is engine_ytdlp
    assert legacy_backend.AppConfig is engine_config.AppConfig
    assert legacy_backend.QueueItem is engine_queue.QueueItem
    assert legacy_backend.LibraryStore is engine_library.LibraryStore


def test_v1_queue_and_library_stores_remain_readable(tmp_path: Path) -> None:
    queue_path, db_path = seed_legacy_stores(tmp_path)
    assert queue_path.is_file() and db_path.is_file()
    queue = EngineQueueStore().load()
    assert [item.id for item in queue.items] == ["legacy000001"]
    item = queue.items[0]
    assert item.title == "Legacy Item"
    assert item.uploader == "Old Channel"
    assert item.selector == "137+140"
    assert item.out_template == "/tmp/legacy.%(ext)s"
    assert item.status == "interrupted"  # stale running items normalize on load
    assert item.mode == "video"
    assert item.extra_args == []

    from yoinktui.backend.library import LibraryStore

    store = LibraryStore()
    try:
        records = store.list_records()
    finally:
        store.close()
    assert [record.id for record in records] == [1]
    assert records[0].status == "running"
    assert records[0].title == "Legacy Item"


def test_legacy_print_config_and_doctor_compatibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from yoinktui.__main__ import main as legacy_main

    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    assert legacy_main(["--print-config", "--cookies", str(cookies)]) == 0
    output = capsys.readouterr().out
    assert f"cookies_file = {json.dumps(str(cookies))}" in output

    from yoinktui.backend.ytdlp import DependencyReport, DependencyStatus

    report = DependencyReport(
        (
            DependencyStatus("yt-dlp", "/usr/bin/yt-dlp", "2026.08.19", True),
            DependencyStatus("ffmpeg", "/usr/bin/ffmpeg", "7.1", True),
        )
    )
    monkeypatch.setattr("yoinktui.__main__.check_dependencies", lambda: report)
    config = tmp_path / "config.toml"
    config.write_text(
        f"[download]\ndir = {json.dumps(str(tmp_path / 'downloads'))}\n"
        f"[network]\ncookies_file = {json.dumps(str(cookies))}\n",
        encoding="utf-8",
    )
    assert legacy_main(["--config", str(config), "--doctor"]) == 0
    doctor_output = capsys.readouterr().out
    assert "yt-dlp" in doctor_output
    assert "download dir is writable" in doctor_output
    assert "cookies file configured" in doctor_output
    assert str(cookies) not in doctor_output


# ---------------------------------------------------------------------------
# Single-writer lock / legacy coexistence
# ---------------------------------------------------------------------------


def test_store_lock_prevents_second_engine_and_releases(tmp_path: Path) -> None:
    lock_path = tmp_path / "engine.lock"
    assert not engine_lock_is_held(lock_path)
    assert lock_holder(lock_path) == {}

    lock = StoreLock(lock_path, purpose="engine")
    lock.acquire()
    lock.acquire()  # idempotent
    try:
        assert lock.locked is True
        assert engine_lock_is_held(lock_path) is True
        holder = lock_holder(lock_path)
        assert holder == {"pid": os.getpid(), "purpose": "engine", "version": 1}
        if os.name != "nt":
            mode = lock_path.stat().st_mode & 0o777
            assert mode == 0o600

        with pytest.raises(StoreLocked) as excinfo:
            StoreLock(lock_path, purpose="engine-2").acquire()
        error = excinfo.value
        assert isinstance(error, EngineError)
        assert error.code == "locked"
        assert error.reason == "locked"
        assert error.holder["purpose"] == "engine"
        assert "another" in error.message.lower() or "Another" in error.message
        assert error.hint and error.action

        svc = EngineService(
            make_config(tmp_path),
            queue_store=EngineQueueStore(tmp_path / "queue.json"),
            lock_path=lock_path,
            probe_func=lambda *a, **k: make_media_info(),
            download_func=lambda *a, **k: iter([]),
        )
        with pytest.raises(StoreLocked):
            svc.start()
        assert svc.started is False
        assert engine_lock_is_held(lock_path) is True
    finally:
        lock.release()
    assert lock.locked is False
    assert engine_lock_is_held(lock_path) is False
    lock.release()  # idempotent

    with StoreLock(lock_path, purpose="next") as second:
        assert second.locked
        assert engine_lock_is_held(lock_path) is True
    assert engine_lock_is_held(lock_path) is False


def test_legacy_cli_refuses_when_engine_lock_is_held(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from yoinktui.__main__ import main as legacy_main

    lock = StoreLock(default_lock_path(), purpose="engine")
    lock.acquire()
    try:
        code = legacy_main(["--no-log", "--dry-run", "https://example.com/watch?v=locked"])
    finally:
        lock.release()
    captured = capsys.readouterr()
    assert code == 1
    assert "Another engine instance" in captured.err
    assert "Stop the running engine" in captured.err

    # With the lock released, the legacy headless dry-run works again.
    from yoinktui import cli as legacy_cli
    from yoinktui.backend.ytdlp import DependencyReport, DependencyStatus

    report = DependencyReport(
        (
            DependencyStatus("yt-dlp", "/usr/bin/yt-dlp", "2026.08.19", True),
            DependencyStatus("ffmpeg", "/usr/bin/ffmpeg", "7.1", True),
        )
    )
    monkeypatch.setattr(legacy_cli, "check_dependencies", lambda: report)
    monkeypatch.setattr(legacy_cli, "probe", lambda url, **kw: make_media_info(url=url))
    assert legacy_main(["--no-log", "--dry-run", "https://example.com/watch?v=unlocked"]) == 0
    output = capsys.readouterr().out
    assert "[dry-run] URL:" in output


def test_engine_start_fails_when_legacy_holds_lock(tmp_path: Path) -> None:
    lock = StoreLock(tmp_path / "engine.lock", purpose="legacy-tui")
    lock.acquire()
    try:
        svc = EngineService(
            make_config(tmp_path),
            queue_store=EngineQueueStore(tmp_path / "queue.json"),
            lock_path=tmp_path / "engine.lock",
            probe_func=lambda *a, **k: make_media_info(),
            download_func=lambda *a, **k: iter([]),
        )
        with pytest.raises(StoreLocked) as excinfo:
            svc.start()
        assert excinfo.value.holder["purpose"] == "legacy-tui"
        assert "legacy-tui" in excinfo.value.message
    finally:
        lock.release()


# ---------------------------------------------------------------------------
# Transport and packaging boundaries
# ---------------------------------------------------------------------------


def test_engine_sources_have_no_tcp_or_ui_imports() -> None:
    sources = sorted(ENGINE_SRC.rglob("*.py"))
    assert sources
    combined = "\n".join(path.read_text(encoding="utf-8") for path in sources)
    for forbidden in (
        "AF_INET",
        "AF_INET6",
        "SOCK_DGRAM",
        "create_connection",
        "import textual",
        "from textual",
    ):
        assert forbidden not in combined, f"forbidden engine reference: {forbidden}"
    assert "socket.AF_UNIX" in combined


def test_engine_imports_without_textual_or_legacy_package() -> None:
    script = (
        "import sys\n"
        "import yoink_engine\n"
        "import yoink_engine.cli\n"
        "import yoink_engine.service\n"
        "import yoink_engine.daemon\n"
        "import yoink_engine.diagnostics\n"
        "assert 'textual' not in sys.modules, 'textual imported by engine'\n"
        "assert not any(m == 'yoinktui' or m.startswith('yoinktui.') for m in sys.modules), "
        "'legacy yoinktui imported by engine'\n"
        "print(yoink_engine.__version__)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()


def test_workspace_packaging_boundaries() -> None:
    engine_data = tomllib.loads(
        (REPO_ROOT / "packages" / "engine" / "pyproject.toml").read_text(encoding="utf-8")
    )
    root_data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert engine_data["project"]["name"] == "yoink-engine"
    assert engine_data["project"]["dependencies"] == []
    assert engine_data["project"]["scripts"]["yoink"] == "yoink_engine.cli:main"
    assert engine_data["project"]["scripts"]["yoinkd"] == "yoink_engine.cli:daemon_main"

    root_deps = root_data["project"]["dependencies"]
    assert "yoink-engine" in root_deps
    assert "textual>=8.2.8" in root_deps
    assert root_data["project"]["scripts"]["yoinktui"] == "yoinktui.__main__:main"
    assert "packages/engine" in root_data["tool"]["uv"]["workspace"]["members"]


def test_protocol_forbids_raw_args_cookies_and_output_paths() -> None:
    base = {"url": "https://example.com/watch?v=abc"}
    for key, value in (
        ("extra_args", ["--exec", "touch /tmp/pwned"]),
        ("yt_dlp_args", ["--cookies", "/etc/passwd"]),
        ("cookies_file", "/etc/passwd"),
        ("output_dir", "/tmp/outside"),
        ("proxy", "http://evil"),
        ("shell", True),
    ):
        with pytest.raises(EngineError) as excinfo:
            validate_params("queue.enqueue", {**base, key: value})
        assert excinfo.value.code in ("invalid_params", "forbidden")
        assert excinfo.value.reason in ("invalid_params", "forbidden")
    assert validate_params("queue.enqueue", base)["url"] == base["url"]
    assert validate_params("hello", {"subscribe": True}) == {"client_id": "", "subscribe": True}


# ---------------------------------------------------------------------------
# Process-control boundary, slow clients, and Windows guards
# ---------------------------------------------------------------------------


def test_process_control_smoke_and_platform_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    options = process.subprocess_start_options()
    child_env = process.child_environment()
    assert isinstance(child_env, dict)
    if os.name == "nt":
        assert "creationflags" in options
        assert child_env.get("PYTHONUTF8") == "1"
    else:
        assert options == {"start_new_session": True}
        assert process._windows_ntdll() is None
        assert process._windows_process_ids(4242) == [4242]
        assert process._windows_suspend_resume(4242, resume=False) is False
        assert process._windows_pause_tree(4242) is False
        assert process._windows_resume_tree(4242) is False

    with pytest.raises(KeyboardInterrupt):
        process.signal_interrupt(signal.SIGINT)
    with pytest.raises(KeyboardInterrupt):
        process.signal_interrupt(signal.SIGTERM)
    process.signal_interrupt(999)  # ignored signal number

    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        **options,
    )
    try:
        time.sleep(0.05)
        paused = process.pause_process_tree(proc.pid)
        if process.supports_pause_resume():
            assert paused is True
        if paused:
            assert process.resume_process_tree(proc.pid) is True
        assert process.terminate_process(proc) is True or proc.poll() is not None
        process.stop_process(proc, grace=2.0)
        assert proc.poll() is not None
    finally:
        if proc.poll() is None:
            process.stop_process(proc, grace=2.0)
        proc.wait(timeout=3)


def test_process_control_spaces_unicode_and_utf8_child(tmp_path: Path) -> None:
    target = tmp_path / "sp ace-ünïcodé" / "out put-日本語.txt"
    target.parent.mkdir()
    text = "héllo wörld 日本語"
    script = (
        "import pathlib, sys\n"
        "path = pathlib.Path(sys.argv[1])\n"
        "path.write_text(sys.argv[2], encoding='utf-8')\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", script, str(target), text],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=process.child_environment(),
        **process.subprocess_start_options(),
    )
    try:
        _, err = proc.communicate(timeout=10)
        assert proc.returncode == 0, err
        assert target.read_text(encoding="utf-8") == text
    finally:
        if proc.poll() is None:
            process.stop_process(proc, grace=2.0)
            proc.wait(timeout=3)


def test_slow_client_session_closes_within_bound() -> None:
    release = threading.Event()

    class BlockingStream(Stream):
        def __init__(self) -> None:
            self.closed = False
            self.writing = threading.Event()

        def readline(self, max_bytes: int, timeout: float | None = None) -> bytes | None:
            return None

        def write_line(self, data: bytes, timeout: float | None = None) -> None:
            self.writing.set()
            release.wait(5.0)
            raise OSError("client went away")

        def close(self) -> None:
            self.closed = True
            release.set()

    stream = BlockingStream()
    session = ClientSession(stream)
    session.subscribed = True
    try:
        session.enqueue_event(event_envelope("progress", {"id": "x"}, seq=1))
        assert stream.writing.wait(timeout=2.0)
        start = time.monotonic()
        session.close()
        elapsed = time.monotonic() - start
        assert elapsed < 2.0
        assert stream.closed is True
        assert session.closed is True
        assert session.send({"ok": False}) is False
        session.enqueue_event(event_envelope("progress", {"id": "x"}, seq=2))
    finally:
        release.set()


def test_protocol_constants_and_events_are_expected_version() -> None:
    assert PROTOCOL_VERSION == 1
    envelope = event_envelope("done", {"id": "item-1", "status": "done"}, seq=7)
    assert envelope == {
        "v": 1,
        "event": "done",
        "data": {"id": "item-1", "status": "done"},
        "seq": 7,
    }
    # Error helpers never leak credentials in messages.
    from yoink_engine.protocol import error_to_dict

    error = EngineError(
        "failed token=supersecret https://example.com/v?token=urlsecret",
        code="network",
        reason="network",
        hint="hint password=hintsecret",
        action="run with --cookies /secret/path",
    )
    payload = error_to_dict(error)
    joined = repr(payload)
    for secret in ("supersecret", "urlsecret", "hintsecret", "/secret/path"):
        assert secret not in joined
    assert "[redacted]" in payload["message"]


def test_config_error_is_redacted_in_protocol_payload() -> None:
    from yoink_engine.protocol import error_to_dict

    payload = error_to_dict(ConfigError("bad proxy=http://user:pass@host:80"))
    assert payload["code"] == "invalid_config"
    assert payload["reason"] == "invalid_config"
    assert "user:pass" not in payload["message"]
    assert "[redacted]" in payload["message"]
