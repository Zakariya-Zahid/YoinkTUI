"""Engine CLI tests: commands, output modes, exit codes, serve, one-shot."""

from __future__ import annotations

import io
import json
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from engine_test_helpers import make_download, make_media_info, make_service
from yoink_engine import __version__, cli
from yoink_engine.config import ConfigError
from yoink_engine.errors import DownloadError, EngineError, ErrorReason
from yoink_engine.locks import engine_lock_is_held
from yoink_engine.ytdlp import ProgressEvent

posix_only = pytest.mark.skipif(
    os.name == "nt", reason="POSIX daemon socket integration tests (Windows pipe tests run on CI)"
)


def run_cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def wait_until(predicate: Any, *, timeout: float = 5.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


# ---------------------------------------------------------------------------
# Parser helpers and exit codes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["https://example.com/v"], ["download", "https://example.com/v"]),
        (["-"], ["download", "-"]),
        (
            ["--config", "cfg.toml", "https://example.com/v"],
            ["download", "--config", "cfg.toml", "https://example.com/v"],
        ),
        (
            ["--socket", "sock", "https://example.com/v"],
            ["download", "--socket", "sock", "https://example.com/v"],
        ),
        (["status"], ["status"]),
        (["--json", "status"], ["--json", "status"]),
        (["--doctor"], ["--doctor"]),
        (["--support-bundle", "bundle.tar.gz"], ["--support-bundle", "bundle.tar.gz"]),
        (["--title", "x"], ["--title", "x"]),
        ([], []),
    ],
)
def test_normalise_argv_shorthand(argv: list[str], expected: list[str]) -> None:
    assert cli._normalise_argv(argv) == expected


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (EngineError("x", reason="network"), cli.EXIT_NETWORK),
        (EngineError("x", reason="auth"), cli.EXIT_AUTH),
        (EngineError("x", reason="geo"), cli.EXIT_GEO),
        (EngineError("x", reason="not_found"), cli.EXIT_NOT_FOUND),
        (EngineError("x", reason="disk"), cli.EXIT_DISK),
        (EngineError("x", reason="ffmpeg_missing"), cli.EXIT_DEPENDENCY),
        (EngineError("x", reason="unsupported"), cli.EXIT_UNSUPPORTED),
        (EngineError("x", reason="no_streams"), cli.EXIT_NO_STREAMS),
        (EngineError("x", reason="cancelled"), cli.EXIT_CANCELLED),
        (EngineError("x", reason="timeout"), cli.EXIT_NETWORK),
        (EngineError("x", reason="daemon_unavailable"), cli.EXIT_DAEMON),
        (EngineError("x", reason="handshake_required"), cli.EXIT_PROTOCOL),
        (EngineError("x", reason="invalid_params"), cli.EXIT_USAGE),
        (EngineError("x", reason="locked"), cli.EXIT_GENERAL),
        (DownloadError("x", ErrorReason.DISK), cli.EXIT_DISK),
        (ConfigError("x"), cli.EXIT_USAGE),
        (KeyboardInterrupt(), cli.EXIT_CANCELLED),
        (RuntimeError("x"), cli.EXIT_GENERAL),
    ],
)
def test_exit_code_mapping(exc: BaseException, expected: int) -> None:
    assert cli.exit_code_for_error(exc) == expected


def test_version_help_and_missing_subcommands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])
    assert excinfo.value.code == 0
    assert __version__ in capsys.readouterr().out

    code, out, err = run_cli(capsys)
    assert code == cli.EXIT_USAGE
    assert "usage: yoink" in out
    assert err == ""

    code, out, err = run_cli(capsys, "queue")
    assert code == cli.EXIT_USAGE
    assert "specify a queue action" in err

    code, out, err = run_cli(capsys, "history")
    assert code == cli.EXIT_USAGE
    assert "specify a history action" in err


def test_config_error_is_json_and_redacted(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: Any, **kwargs: Any) -> Any:
        raise ConfigError("bad config token=supersecret")

    monkeypatch.setattr(cli, "_load_cli_config", fail)
    code, out, err = run_cli(capsys, "--json", "status")
    assert code == cli.EXIT_USAGE
    payload = json.loads(out)
    assert payload["event"] == "error"
    assert payload["error"]["code"] == "invalid_config"
    assert payload["error"]["reason"] == "invalid_config"
    assert "supersecret" not in out
    assert "[redacted]" in payload["error"]["message"]
    assert "Error:" in err


# ---------------------------------------------------------------------------
# Doctor and support bundle
# ---------------------------------------------------------------------------


def test_doctor_cli_human_json_and_exit(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[Any, Any, Any]] = []

    def fake_doctor(config_path: Any, *, socket_path: Any, config: Any) -> dict[str, Any]:
        calls.append((config_path, socket_path, config))
        return {
            "dependencies_ok": True,
            "download_dir": {"writable": True},
            "marker": "doctor",
        }

    monkeypatch.setattr(cli, "collect_doctor", fake_doctor)
    monkeypatch.setattr(cli, "render_doctor", lambda report: "DOCTOR TEXT\n")

    code, out, err = run_cli(capsys, "--doctor")
    assert code == cli.EXIT_SUCCESS
    assert out == "DOCTOR TEXT\n\n"
    assert err == ""
    assert calls

    code, out, err = run_cli(capsys, "--json", "doctor")
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out)["marker"] == "doctor"
    assert err == ""

    monkeypatch.setattr(
        cli,
        "collect_doctor",
        lambda *a, **k: {"dependencies_ok": False, "download_dir": {"writable": True}},
    )
    code, _out, _err = run_cli(capsys, "doctor")
    assert code == cli.EXIT_GENERAL

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise ConfigError("broken")

    monkeypatch.setattr(cli, "_load_cli_config", fail)
    code, out, err = run_cli(capsys, "--doctor")
    assert code == cli.EXIT_USAGE
    assert "Error: broken" in err


def test_support_bundle_cli_paths_and_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[Any, Any, Any, Any]] = []
    target = tmp_path / "bundle.tar.gz"

    def fake_bundle(output: Any, **kwargs: Any) -> Path:
        seen.append(
            (output, kwargs.get("config_path"), kwargs.get("socket_path"), kwargs.get("config"))
        )
        return target

    monkeypatch.setattr(cli, "create_support_bundle", fake_bundle)

    code, out, err = run_cli(capsys, "--support-bundle", str(target))
    assert code == cli.EXIT_SUCCESS
    assert out == f"{target}\n"
    assert err == ""
    assert seen[-1][0] == target

    code, out, err = run_cli(capsys, "--json", "support-bundle", str(target))
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out) == {"path": str(target)}

    code, out, err = run_cli(capsys, "support-bundle")
    assert code == cli.EXIT_SUCCESS
    assert out == f"{target}\n"
    assert seen[-1][0] is None

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise OSError("disk full")

    monkeypatch.setattr(cli, "create_support_bundle", fail)
    code, out, err = run_cli(capsys, "support-bundle", str(target))
    assert code == cli.EXIT_GENERAL
    assert "disk full" in err


def test_support_bundle_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "actual.tar.gz"
    code, out, err = run_cli(capsys, "--support-bundle", str(target))
    assert code == cli.EXIT_SUCCESS, err
    assert target.is_file()
    assert out.strip() == str(target)


# ---------------------------------------------------------------------------
# Serve and daemon entry points
# ---------------------------------------------------------------------------


def test_serve_signal_shutdown_and_daemon_main(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    instances: list[Any] = []

    class FakeDaemon:
        def __init__(
            self, config: Any, *, socket_path: Any = None, idle_timeout: float = 0
        ) -> None:
            self.config = config
            self.socket_path = socket_path
            self.idle_timeout = idle_timeout
            self.shutdown_called = False
            instances.append(self)

        def serve_forever(self) -> None:
            raise KeyboardInterrupt

        def request_shutdown(self) -> None:
            self.shutdown_called = True

    monkeypatch.setattr(cli, "EngineDaemon", FakeDaemon)
    before_term = signal.getsignal(signal.SIGTERM)
    code, out, err = run_cli(
        capsys,
        "serve",
        "--no-log",
        "--socket",
        "/tmp/fake-engine.sock",
        "--idle-timeout",
        "1.5",
        "--log-level",
        "WARNING",
    )
    assert code == cli.EXIT_SUCCESS
    assert out == "" and err == ""
    assert instances[-1].shutdown_called is True
    assert instances[-1].socket_path == "/tmp/fake-engine.sock"
    assert instances[-1].idle_timeout == 1.5
    assert instances[-1].config.log_level == "WARNING"
    assert signal.getsignal(signal.SIGTERM) is before_term

    code = cli.daemon_main(["--version"])
    assert code == cli.EXIT_SUCCESS
    assert capsys.readouterr().out.startswith("yoinkd ")

    code = cli.daemon_main(["--no-log", "--socket", "/tmp/fake-engine-2.sock"])
    assert code == cli.EXIT_SUCCESS
    assert instances[-1].shutdown_called is True
    assert instances[-1].socket_path == "/tmp/fake-engine-2.sock"


def test_serve_daemon_failure_exit_code(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    class BrokenDaemon:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def serve_forever(self) -> None:
            raise RuntimeError("boom")

    monkeypatch.setattr(cli, "EngineDaemon", BrokenDaemon)
    code, _out, err = run_cli(capsys, "serve", "--no-log")
    assert code == cli.EXIT_GENERAL
    assert "boom" in err


# ---------------------------------------------------------------------------
# Daemon-backed status/queue/history/probe
# ---------------------------------------------------------------------------


@posix_only
def test_status_cli_human_and_json(capsys: pytest.CaptureFixture[str], daemon_factory: Any) -> None:
    _daemon, endpoint, _svc = daemon_factory()
    code, out, err = run_cli(capsys, "--socket", endpoint, "status")
    assert code == cli.EXIT_SUCCESS
    assert f"engine {__version__}" in out
    assert "daemon pid" in out
    assert "queue items: 0" in out
    assert "history: 0 total" in out
    assert err == ""

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "status")
    assert code == cli.EXIT_SUCCESS
    payload = json.loads(out)
    assert payload["daemon"]["socket"] == endpoint
    assert payload["queue_count"] == 0
    assert payload["history"]["total"] == 0

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "queue", "list")
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out) == {"items": []}

    code, out, err = run_cli(capsys, "--socket", endpoint, "queue", "list")
    assert code == cli.EXIT_SUCCESS
    assert out == "Queue is empty.\n"


@posix_only
def test_queue_add_get_list_and_history(
    capsys: pytest.CaptureFixture[str], daemon_factory: Any, service_factory: Any
) -> None:
    svc = service_factory()
    _daemon, endpoint, _svc = daemon_factory(service=svc, config=svc.config)
    url = "https://example.com/watch?v=cli"

    code, out, err = run_cli(
        capsys,
        "--json",
        "--socket",
        endpoint,
        "queue",
        "add",
        url,
        "--title",
        "CLI Item",
        "--mode",
        "audio",
        "--start",
        "1",
        "--end",
        "2",
        "--wait",
    )
    assert code == cli.EXIT_SUCCESS, err
    item = json.loads(out)
    assert item["status"] == "done"
    assert item["title"] == "CLI Item"
    assert item["mode"] == "audio"
    assert item["section"] == {"start": 1.0, "end": 2.0, "precise": False}
    item_id = item["id"]

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "queue", "list")
    assert code == cli.EXIT_SUCCESS
    items = json.loads(out)["items"]
    assert [entry["id"] for entry in items] == [item_id]
    assert items[0]["status"] == "done"

    code, out, err = run_cli(capsys, "--socket", endpoint, "queue", "list")
    assert code == cli.EXIT_SUCCESS
    assert item_id in out and "CLI Item" in out and "done" in out

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "queue", "get", item_id)
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out)["id"] == item_id

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "history", "list")
    assert code == cli.EXIT_SUCCESS
    records = json.loads(out)["items"]
    assert len(records) == 1
    record = records[0]
    assert record["title"] == "CLI Item"
    record_id = record["id"]

    code, out, err = run_cli(capsys, "--socket", endpoint, "history", "list")
    assert code == cli.EXIT_SUCCESS
    assert "CLI Item" in out and "done" in out

    code, out, err = run_cli(
        capsys, "--json", "--socket", endpoint, "history", "show", str(record_id)
    )
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out)["url"] == record["url"]

    code, out, err = run_cli(capsys, "--socket", endpoint, "history", "show", str(record_id))
    assert code == cli.EXIT_SUCCESS
    assert f"url: {record['url']}" in out

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "history", "stats")
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out)["total"] == 1

    code, out, err = run_cli(capsys, "--socket", endpoint, "history", "stats")
    assert code == cli.EXIT_SUCCESS
    assert "total: 1" in out

    code, out, err = run_cli(capsys, "--socket", endpoint, "queue", "get", "missing")
    assert code == cli.EXIT_NOT_FOUND
    assert "No queue item" in err


@posix_only
def test_queue_controls_and_top_level_aliases(
    capsys: pytest.CaptureFixture[str], daemon_factory: Any, service_factory: Any
) -> None:
    gate = threading.Event()
    svc = service_factory(download_func=make_download(gate=gate))
    _daemon, endpoint, _svc = daemon_factory(service=svc, config=svc.config)

    code, out, err = run_cli(
        capsys, "--json", "--socket", endpoint, "queue", "add", "https://example.com/watch?v=run"
    )
    assert code == cli.EXIT_SUCCESS, err
    running = json.loads(out)["id"]
    assert wait_until(lambda: svc.queue_get(running)["status"] == "running")

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "pause", running)
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out)["paused"] is True

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "resume", running)
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out)["paused"] is False

    code, out, err = run_cli(
        capsys, "--json", "--socket", endpoint, "queue", "add", "https://example.com/watch?v=wait"
    )
    assert code == cli.EXIT_SUCCESS, err
    pending = json.loads(out)["id"]

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "queue", "cancel", pending)
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out)["status"] == "cancelled"

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "queue", "remove", pending)
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out) == {"id": pending, "removed": True}

    code, out, err = run_cli(capsys, "--socket", endpoint, "remove", pending)
    assert code == cli.EXIT_NOT_FOUND
    assert "No queue item" in err

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "cancel", running)
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out)["status"] == "cancelled"
    assert wait_until(lambda: svc.queue_get(running)["status"] == "cancelled")

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "remove", running)
    assert code == cli.EXIT_SUCCESS
    assert json.loads(out)["removed"] is True

    gate.set()


@posix_only
def test_probe_cli_human_json_playlist_and_errors(
    capsys: pytest.CaptureFixture[str], daemon_factory: Any
) -> None:
    _daemon, endpoint, _svc = daemon_factory()
    url = "https://example.com/watch?v=abc"

    code, out, err = run_cli(capsys, "--socket", endpoint, "probe", url)
    assert code == cli.EXIT_SUCCESS
    assert "Title: Test Video" in out
    assert "Uploader: Test Channel" in out
    assert "Duration: 120.0s" in out
    assert "Video formats: 1" in out
    assert "Audio formats: 1" in out

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "probe", url)
    assert code == cli.EXIT_SUCCESS
    payload = json.loads(out)
    assert payload["title"] == "Test Video"
    assert len(payload["video_formats"]) == 1

    code, out, err = run_cli(
        capsys,
        "--socket",
        endpoint,
        "probe",
        "https://example.com/playlist",
        "--playlist",
        "--playlist-items",
        "2",
    )
    assert code == cli.EXIT_SUCCESS
    assert "Entries: 1" in out
    assert "- Two" in out

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "probe", "ftp://bad")
    assert code == cli.EXIT_USAGE
    assert "http:// or https://" in err


@posix_only
def test_daemon_unavailable_errors_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = str(tmp_path / "missing.sock")
    code, out, err = run_cli(capsys, "--json", "--socket", missing, "status")
    assert code == cli.EXIT_DAEMON
    payload = json.loads(out)
    assert payload["event"] == "error"
    assert payload["error"]["reason"] == "daemon_unavailable"
    assert "Error:" in err

    code, out, err = run_cli(capsys, "--socket", missing, "probe", "https://example.com/v")
    assert code == cli.EXIT_DAEMON
    assert "Error:" in err


# ---------------------------------------------------------------------------
# One-shot downloads
# ---------------------------------------------------------------------------


def _media_probe(*args: Any, **kwargs: Any) -> Any:
    return make_media_info()


def _fast_download(url: str, **kwargs: Any) -> Any:
    yield ProgressEvent(kind="download", status="downloading", downloaded=5, total=10)
    yield ProgressEvent(kind="done", filename="/tmp/cli.mp4")


@posix_only
def test_one_shot_attaches_daemon_json_human_and_quiet(
    capsys: pytest.CaptureFixture[str], daemon_factory: Any, service_factory: Any
) -> None:
    def events_download(url: str, **kwargs: Any) -> Any:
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

    svc = service_factory(download_func=events_download)
    _daemon, endpoint, _svc = daemon_factory(service=svc, config=svc.config)
    url = "https://example.com/watch?v=one"

    code, out, err = run_cli(capsys, "--json", "--socket", endpoint, "download", url)
    assert code == cli.EXIT_SUCCESS, err
    events = [json.loads(line) for line in out.splitlines() if line.strip()]
    names = {event["event"] for event in events}
    assert {"queued", "started", "progress", "done"} <= names
    done = next(event for event in events if event["event"] == "done")
    assert done["path"] == "/tmp/out.mp4"
    assert done["status"] == "done"

    code, out, err = run_cli(capsys, "--socket", endpoint, "download", url)
    assert code == cli.EXIT_SUCCESS, err
    assert "[yoink] Queued:" in out
    assert "[yoink] Starting:" in out
    assert "[yoink] Completed:" in out

    code, out, err = run_cli(capsys, "--quiet", "--socket", endpoint, "download", url)
    assert code == cli.EXIT_SUCCESS, err
    assert out == ""


def test_one_shot_implicit_embedded(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import yoink_engine.service as service_module

    monkeypatch.setenv("YOINK_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(service_module, "probe", _media_probe)
    monkeypatch.setattr(service_module, "download", _fast_download)
    code, out, err = run_cli(capsys, "download", "https://example.com/watch?v=embedded")
    assert code == cli.EXIT_SUCCESS, err
    assert "[yoink] Completed:" in out
    assert not engine_lock_is_held()


def test_one_shot_explicit_socket_is_attach_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = str(tmp_path / "missing.sock")
    code, out, err = run_cli(capsys, "--socket", missing, "download", "https://example.com/v")
    assert code == cli.EXIT_DAEMON
    assert "Error:" in err
    assert out == ""


def test_one_shot_dry_run_print_command_and_multiple_urls(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("YOINK_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    calls: list[str] = []

    def fake_probe(url: str, **kwargs: Any) -> Any:
        calls.append(url)
        return make_media_info(url=url, title=f"Title {url[-1]}")

    monkeypatch.setattr(cli, "probe_media", fake_probe)

    code, out, err = run_cli(
        capsys, "download", "--dry-run", "https://example.com/v1", "https://example.com/v2"
    )
    assert code == cli.EXIT_SUCCESS, err
    assert calls == ["https://example.com/v1", "https://example.com/v2"]
    assert out.count("[dry-run] URL:") == 2
    assert "Title 1" in out and "Title 2" in out

    code, out, err = run_cli(capsys, "--dry-run", "https://example.com/v1")
    assert code == cli.EXIT_SUCCESS, err
    assert out.count("[dry-run] URL:") == 1

    code, out, err = run_cli(capsys, "--json", "download", "--dry-run", "https://example.com/v1")
    assert code == cli.EXIT_SUCCESS
    payload = json.loads(out)
    assert payload["event"] == "dry_run"
    assert payload["url"] == "https://example.com/v1"
    assert payload["command"][0].endswith("yt-dlp")
    assert "https://example.com/v1" in payload["command"]

    code, out, err = run_cli(
        capsys, "download", "--print-command", "--dry-run", "https://example.com/v1"
    )
    assert code == cli.EXIT_SUCCESS
    assert out.startswith("yt-dlp ")
    assert "[dry-run]" not in out

    def failing_probe(url: str, **kwargs: Any) -> Any:
        raise DownloadError("private video", ErrorReason.AUTH)

    monkeypatch.setattr(cli, "probe_media", failing_probe)
    code, out, err = run_cli(
        capsys, "download", "--dry-run", "https://example.com/v1", "https://example.com/v2"
    )
    assert code == cli.EXIT_AUTH
    assert "Error:" in err


def test_one_shot_stdin_and_empty_stdin(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("YOINK_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    seen: list[str] = []

    def fake_probe(url: str, **kwargs: Any) -> Any:
        seen.append(url)
        return make_media_info(url=url)

    monkeypatch.setattr(cli, "probe_media", fake_probe)
    monkeypatch.setattr(
        sys, "stdin", io.StringIO("https://example.com/a\n# comment\n\nhttps://example.com/b\n")
    )
    code, out, err = run_cli(capsys, "download", "--dry-run", "-")
    assert code == cli.EXIT_SUCCESS, err
    assert seen == ["https://example.com/a", "https://example.com/b"]
    assert "https://example.com/a" in out
    assert "https://example.com/b" in out
    assert "# comment" not in out

    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    code, out, err = run_cli(capsys, "download", "-")
    assert code == cli.EXIT_USAGE
    assert "No URLs provided" in err


def test_one_shot_invalid_section_and_preset(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("YOINK_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(cli, "probe_media", _media_probe)

    code, out, err = run_cli(
        capsys, "download", "--dry-run", "https://example.com/v", "--start", "nope"
    )
    assert code == cli.EXIT_USAGE
    assert "Invalid clip time" in err

    code, out, err = run_cli(
        capsys,
        "download",
        "--dry-run",
        "https://example.com/v",
        "--start",
        "5",
        "--end",
        "5",
    )
    assert code == cli.EXIT_USAGE
    assert "--end must be after --start" in err

    code, out, err = run_cli(
        capsys, "download", "--dry-run", "https://example.com/v", "--preset", "missing"
    )
    assert code == cli.EXIT_NOT_FOUND
    assert "Unknown preset" in err


@posix_only
def test_one_shot_failure_and_timeout_exit_codes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    daemon_factory: Any,
    service_factory: Any,
    short_socket: Callable[[str], Path],
) -> None:
    def failing(url: str, **kwargs: Any) -> Any:
        raise DownloadError("network down", ErrorReason.NETWORK)

    failing_svc = service_factory(download_func=failing)
    _daemon, endpoint, _svc = daemon_factory(
        service=failing_svc,
        config=failing_svc.config,
        socket_path=short_socket("failing.sock"),
    )
    code, out, err = run_cli(
        capsys, "--json", "--socket", endpoint, "download", "https://example.com/fail"
    )
    assert code == cli.EXIT_NETWORK
    events = [json.loads(line) for line in out.splitlines() if line.strip()]
    failed = next(event for event in events if event["event"] == "failed")
    assert failed["reason"] == "network"
    assert "Error:" in err

    gate = threading.Event()
    slow_dir = tmp_path / "slow"
    slow_dir.mkdir()
    slow_svc = make_service(slow_dir, download_func=make_download(gate=gate))
    _daemon2, endpoint2, _svc2 = daemon_factory(
        service=slow_svc,
        config=slow_svc.config,
        socket_path=short_socket("slow.sock"),
    )
    code, out, err = run_cli(
        capsys, "--socket", endpoint2, "download", "https://example.com/slow", "--timeout", "0.2"
    )
    assert code == cli.EXIT_NETWORK
    assert "timed out" in err.lower()
    item = slow_svc.queue_list()[0]
    assert wait_until(lambda: slow_svc.queue_get(item["id"])["status"] == "cancelled")
    gate.set()


def test_one_shot_keyboard_interrupt_cancels(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeClient:
        def __init__(self) -> None:
            self.cancelled: list[str] = []
            self.closed = False

        def add_event_listener(self, callback: Any) -> Any:
            return lambda: None

        def enqueue(self, url: str, **kwargs: Any) -> dict[str, Any]:
            return {"id": "item-1"}

        def wait_for_item(self, item_id: str, **kwargs: Any) -> dict[str, Any]:
            raise KeyboardInterrupt

        def cancel(self, item_id: str) -> dict[str, Any]:
            self.cancelled.append(item_id)
            return {"id": item_id}

        def close(self) -> None:
            self.closed = True

    client = FakeClient()
    monkeypatch.setattr(cli, "_open_one_shot_client", lambda args, config: client)
    code, out, err = run_cli(capsys, "download", "https://example.com/v")
    assert code == cli.EXIT_CANCELLED
    assert client.cancelled == ["item-1"]
    assert client.closed is True


def test_one_shot_reporter_emits_terminal_from_result(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeClient:
        def add_event_listener(self, callback: Any) -> Any:
            return lambda: None

        def enqueue(self, url: str, **kwargs: Any) -> dict[str, Any]:
            return {"id": "item-1"}

        def wait_for_item(self, item_id: str, **kwargs: Any) -> dict[str, Any]:
            return {
                "id": item_id,
                "title": "Demo",
                "status": "done",
                "output_path": "/tmp/out.mp4",
            }

        def close(self) -> None:
            return None

    monkeypatch.setattr(cli, "_open_one_shot_client", lambda args, config: FakeClient())
    code, out, err = run_cli(capsys, "download", "https://example.com/v")
    assert code == cli.EXIT_SUCCESS, err
    assert "[yoink] Completed: /tmp/out.mp4" in out

    code, out, err = run_cli(capsys, "--json", "download", "https://example.com/v")
    assert code == cli.EXIT_SUCCESS, err
    events = [json.loads(line) for line in out.splitlines() if line.strip()]
    done = next(event for event in events if event["event"] == "done")
    assert done["path"] == "/tmp/out.mp4"
    assert done["status"] == "done"
