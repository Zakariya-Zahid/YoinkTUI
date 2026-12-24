"""Diagnostics, doctor reporting, and redacted support bundles.

The support bundle is deliberately assembled from *sanitised* in-memory
values rather than by copying config/cookie files or the environment.  The
redaction contract is documented in ``docs/contracts/diagnostics.md``.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import platform
import stat
import sys
import tarfile
import time
from pathlib import Path
from typing import Any

from yoink_engine import __version__
from yoink_engine.config import (
    AppConfig,
    config_to_dict,
    data_dir,
    default_config_path,
    load_config,
    state_dir,
    to_toml,
)
from yoink_engine.errors import EngineError
from yoink_engine.ipc import default_socket_path
from yoink_engine.library import LibraryStore
from yoink_engine.log import (
    REDACTED,
    log_dir,
    log_file_path,
    read_last_error,
    redact_data,
    redact_mapping,
    redact_text,
    redact_url,
)
from yoink_engine.protocol import PROTOCOL_MINOR, PROTOCOL_VERSION
from yoink_engine.queue import QueueStore
from yoink_engine.ytdlp import DependencyReport, check_dependencies


def _dependency_dicts(report: DependencyReport) -> list[dict[str, Any]]:
    return [
        {
            "tool": status.tool,
            "path": status.path,
            "version": status.version,
            "ok": status.ok,
            "detail": redact_text(status.detail),
        }
        for status in report.tools
    ]


def _daemon_status(config: AppConfig, socket_path: str | Path | None = None) -> dict[str, Any]:
    endpoint = default_socket_path(config, socket_path)
    result: dict[str, Any] = {"socket": endpoint, "running": False}
    # Avoid connecting when the Unix socket clearly doesn't exist; on Windows
    # named pipes are not filesystem entries, so attempt a short connect.
    if os.name != "nt":
        path = Path(endpoint)
        if not path.exists():
            result["detail"] = "socket not found"
            return result
    try:
        from yoink_engine.client import RemoteEngineClient

        client = RemoteEngineClient(
            socket_path=endpoint,
            config=config,
            timeout=1.0,
            connect_timeout=0.25,
            client_id="doctor",
        )
        try:
            client.start()
            status = client.status()
        finally:
            client.close()
        result["running"] = True
        result["status"] = redact_data(status)
    except EngineError as exc:
        result["detail"] = redact_text(str(exc))
    except Exception as exc:  # pragma: no cover - diagnostic must never crash
        result["detail"] = redact_text(str(exc))
    return result


def collect_doctor(
    config_path: Path | None = None,
    *,
    socket_path: str | Path | None = None,
    config: AppConfig | None = None,
    dependency_report: DependencyReport | None = None,
) -> dict[str, Any]:
    """Collect a JSON-friendly diagnostic report without network access."""
    cfg = config if config is not None else load_config(config_path)
    report = dependency_report if dependency_report is not None else check_dependencies()
    cfg_path = Path(config_path).expanduser() if config_path is not None else default_config_path()

    download_writable: bool | None = None
    download_error = ""
    try:
        cfg.download_dir.mkdir(parents=True, exist_ok=True)
        probe = cfg.download_dir / ".yoink-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        download_writable = True
    except OSError as exc:
        download_writable = False
        download_error = str(exc)

    daemon = _daemon_status(cfg, socket_path)
    last_error = read_last_error()
    return {
        "title": "Yoink Engine",
        "engine": {
            "version": __version__,
            "protocol_version": PROTOCOL_VERSION,
            "protocol_minor": PROTOCOL_MINOR,
        },
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "executable": sys.executable,
        },
        "dependencies": _dependency_dicts(report),
        "dependencies_ok": report.ok,
        "paths": {
            "config_file": str(cfg_path),
            "config_exists": cfg_path.is_file(),
            "data_dir": str(data_dir()),
            "state_dir": str(state_dir()),
            "log_file": str(log_file_path()),
            "last_error_file": str(state_dir() / "last_error.txt"),
            "socket": default_socket_path(cfg, socket_path),
            "support_bundle": "yoink --support-bundle",
        },
        "logging": {
            "enabled": cfg.log_enabled,
            "level": cfg.log_level,
            "max_bytes": cfg.log_max_bytes,
            "backup_count": cfg.log_backup_count,
            "log_file": str(log_file_path()),
        },
        "download_dir": {
            "path": str(cfg.download_dir),
            "writable": download_writable,
            "error": redact_text(download_error),
        },
        "cookies": {
            "configured": bool(cfg.cookies_file or cfg.cookies_from_browser),
            "source": (
                "file" if cfg.cookies_file else ("browser" if cfg.cookies_from_browser else "")
            ),
        },
        "warnings": [redact_text(warning) for warning in cfg.warnings],
        "daemon": daemon,
        "terminal": {
            "term": os.environ.get("TERM", ""),
            "colorterm": os.environ.get("COLORTERM", ""),
            "term_program": os.environ.get("TERM_PROGRAM", ""),
            "tty": bool(getattr(sys.stdout, "isatty", lambda: False)()),
        },
        "last_error": last_error,
    }


def render_doctor(report: dict[str, Any], *, title: str = "Yoink Engine doctor") -> str:
    """Render a diagnostic report as readable terminal text."""
    lines: list[str] = [title]
    engine = report.get("engine", {})
    lines.append(
        f"engine: {engine.get('version', '?')} "
        f"(protocol v{engine.get('protocol_version', '?')}.{engine.get('protocol_minor', 0)})"
    )
    plat = report.get("platform", {})
    lines.append(
        f"platform: {plat.get('system', '?')} {plat.get('release', '?')} "
        f"({plat.get('machine', '?')}); Python {plat.get('python', '?')}"
    )
    for dep in report.get("dependencies", []):
        mark = "✓" if dep.get("ok") else "✗"
        version = f" {dep['version']}" if dep.get("version") else ""
        path = f" ({dep['path']})" if dep.get("path") else ""
        lines.append(f"{mark} {dep.get('tool')}:{version}{path}")
        if dep.get("detail"):
            lines.append(f"  ! {dep['detail']}")
    paths = report.get("paths", {})
    lines.append(f"config file: {paths.get('config_file', '')}")
    download = report.get("download_dir", {})
    lines.append(f"download dir: {download.get('path', '')}")
    if download.get("writable"):
        lines.append("✓ download dir is writable")
    else:
        detail = download.get("error") or "unavailable"
        lines.append(f"✗ download dir is not writable: {detail}")
    cookies = report.get("cookies", {})
    if cookies.get("source") == "file":
        lines.append("✓ cookies file configured")
    elif cookies.get("source") == "browser":
        lines.append("✓ cookies from browser configured")
    daemon = report.get("daemon", {})
    if daemon.get("running"):
        status = daemon.get("status", {})
        daemon_info = status.get("daemon", {}) if isinstance(status, dict) else {}
        lines.append(
            f"✓ daemon running (pid {daemon_info.get('pid', '?')}) at {daemon.get('socket', '')}"
        )
    else:
        lines.append(
            f"daemon: not running at {daemon.get('socket', '')}"
            + (f" ({daemon.get('detail')})" if daemon.get("detail") else "")
        )
    logging_info = report.get("logging", {})
    lines.append(
        f"log file: {logging_info.get('log_file', paths.get('log_file', ''))} "
        f"(enabled={logging_info.get('enabled')}, level={logging_info.get('level')})"
    )
    lines.append(f"support bundle: {paths.get('support_bundle', 'yoink --support-bundle')}")
    terminal = report.get("terminal", {})
    if terminal:
        lines.append(
            f"terminal: TERM={terminal.get('term') or '-'} "
            f"COLORTERM={terminal.get('colorterm') or '-'} tty={bool(terminal.get('tty'))}"
        )
    lines.append(f"last error: {report.get('last_error') or '(none)'}")
    for warning in report.get("warnings", []):
        lines.append(f"! {warning}")
    return "\n".join(lines)


def _sanitised_config(config: AppConfig) -> AppConfig:
    """Return a copy of config safe to export in a support bundle."""
    proxy = REDACTED if config.proxy else None
    webhook = REDACTED if config.hook_webhook_url else ""
    commands = [redact_text(command) for command in config.hook_commands]
    extra_args: list[str] = []
    skip_next = False
    for index, arg in enumerate(config.extra_args):
        if skip_next:
            extra_args.append(REDACTED)
            skip_next = False
            continue
        lowered = arg.lower()
        if lowered in (
            "--proxy",
            "--cookies",
            "--add-header",
            "--user-agent",
            "--password",
            "--token",
        ):
            extra_args.append(arg)
            skip_next = index + 1 < len(config.extra_args)
            continue
        extra_args.append(redact_text(arg))
    return dataclasses.replace(
        config,
        proxy=proxy,
        cookies_file=None,
        cookies_from_browser=REDACTED if config.cookies_from_browser else None,
        extra_args=tuple(extra_args),
        hook_commands=commands,
        hook_webhook_url=webhook,
        warnings=[redact_text(w) for w in config.warnings],
    )


def _queue_summary() -> dict[str, Any]:
    queue = QueueStore().load()
    counts: dict[str, int] = {}
    items: list[dict[str, Any]] = []
    for item in queue.items[:200]:
        counts[item.status] = counts.get(item.status, 0) + 1
        items.append(
            {
                "id": item.id,
                "url": redact_url(item.url),
                "title": redact_text(item.title),
                "uploader": redact_text(item.uploader),
                "status": item.status,
                "section": (
                    None
                    if item.section is None
                    else {
                        "start": item.section.start,
                        "end": item.section.end,
                        "precise": item.section.precise,
                    }
                ),
                "error": redact_text(item.error),
                "output_path": redact_text(item.output_path),
            }
        )
    return {"counts": counts, "total": len(queue.items), "items": items}


def _history_summary() -> dict[str, Any]:
    database = data_dir() / "library.db"
    if not database.is_file():
        return {"available": False, "stats": {}, "records": []}
    store: LibraryStore | None = None
    try:
        store = LibraryStore(database)
        stats = store.stats()
        records = []
        for record in store.list_records(limit=100):
            records.append(
                {
                    "id": record.id,
                    "url": redact_url(record.url),
                    "title": redact_text(record.title),
                    "uploader": redact_text(record.uploader),
                    "status": record.status,
                    "path": redact_text(record.path),
                    "started_at": record.started_at,
                    "finished_at": record.finished_at,
                    "error_reason": redact_text(record.error_reason),
                }
            )
        return {"available": True, "stats": stats, "records": records}
    except Exception as exc:  # pragma: no cover - diagnostic fallback
        return {"available": False, "error": redact_text(str(exc)), "records": []}
    finally:
        if store is not None:
            with contextlib.suppress(Exception):
                store.close()


def _environment_summary() -> dict[str, str]:
    allowed_exact = {
        "DEBUG",
        "TERM",
        "COLORTERM",
        "TERM_PROGRAM",
        "SHELL",
        "LANG",
        "LC_ALL",
        "USERPROFILE",
        "HOME",
    }
    selected = {
        key: value
        for key, value in os.environ.items()
        if key in allowed_exact or key.startswith(("YOINK_", "YOINKTUI_", "XDG_"))
    }
    return redact_mapping(selected)


def _redacted_logs(limit_bytes: int = 4_000_000) -> dict[str, bytes]:
    root = log_dir()
    files: dict[str, bytes] = {}
    if not root.is_dir():
        return files
    used = 0
    candidates = sorted(
        (path for path in root.iterdir() if path.is_file() and path.name.startswith("yoink.log")),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for path in candidates:
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if used + len(raw) > limit_bytes:
            raw = raw[: max(0, limit_bytes - used)]
        if not raw:
            continue
        text = raw.decode("utf-8", errors="replace")
        redacted = redact_text(text).encode("utf-8")
        files[f"logs/{path.name}"] = redacted
        used += len(raw)
        if used >= limit_bytes:
            break
    return files


def _add_tar_bytes(tar: tarfile.TarFile, arcname: str, data: bytes) -> None:
    info = tarfile.TarInfo(name=arcname)
    info.size = len(data)
    info.mode = 0o600
    info.mtime = int(time.time())
    tar.addfile(info, io.BytesIO(data))


def default_bundle_path() -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    return Path.cwd() / f"yoink-support-{stamp}.tar.gz"


def create_support_bundle(
    output: Path | str | None = None,
    *,
    config_path: Path | None = None,
    socket_path: str | Path | None = None,
    config: AppConfig | None = None,
) -> Path:
    """Create a redacted ``tar.gz`` support bundle and return its path."""
    cfg = config if config is not None else load_config(config_path)
    report = collect_doctor(
        config_path,
        socket_path=socket_path,
        config=cfg,
    )
    if output is None:
        target = default_bundle_path()
    else:
        candidate = Path(output).expanduser()
        if candidate.exists() and candidate.is_dir():
            target = candidate / default_bundle_path().name
        elif str(output).endswith((os.sep, "/")):
            candidate.mkdir(parents=True, exist_ok=True)
            target = candidate / default_bundle_path().name
        else:
            target = candidate
    target.parent.mkdir(parents=True, exist_ok=True)

    sanitised = _sanitised_config(cfg)
    doctor_text = render_doctor(report)
    config_text = to_toml(sanitised)
    # Explicitly make sure sensitive network values aren't present even if a
    # future config key is added without updating _sanitised_config.
    config_data = config_to_dict(sanitised)
    queue_data = _queue_summary()
    history_data = _history_summary()
    environment = _environment_summary()
    log_files = _redacted_logs()
    manifest = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "engine_version": __version__,
        "protocol_version": PROTOCOL_VERSION,
        "protocol_minor": PROTOCOL_MINOR,
        "redaction": REDACTED,
        "files": [
            "manifest.json",
            "doctor.txt",
            "doctor.json",
            "config.redacted.toml",
            "config.redacted.json",
            "queue.summary.json",
            "history.summary.json",
            "environment.json",
            "last_error.txt",
            *sorted(log_files),
        ],
    }
    try:
        with tarfile.open(target, "w:gz") as tar:
            _add_tar_bytes(
                tar,
                "manifest.json",
                json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"),
            )
            _add_tar_bytes(tar, "doctor.txt", (doctor_text + "\n").encode("utf-8"))
            _add_tar_bytes(
                tar,
                "doctor.json",
                json.dumps(redact_data(report), indent=2, sort_keys=True).encode("utf-8"),
            )
            _add_tar_bytes(tar, "config.redacted.toml", config_text.encode("utf-8"))
            _add_tar_bytes(
                tar,
                "config.redacted.json",
                json.dumps(redact_data(config_data), indent=2, sort_keys=True).encode("utf-8"),
            )
            _add_tar_bytes(
                tar,
                "queue.summary.json",
                json.dumps(redact_data(queue_data), indent=2, sort_keys=True).encode("utf-8"),
            )
            _add_tar_bytes(
                tar,
                "history.summary.json",
                json.dumps(redact_data(history_data), indent=2, sort_keys=True).encode("utf-8"),
            )
            _add_tar_bytes(
                tar,
                "environment.json",
                json.dumps(environment, indent=2, sort_keys=True).encode("utf-8"),
            )
            _add_tar_bytes(
                tar,
                "last_error.txt",
                (read_last_error() + "\n").encode("utf-8"),
            )
            for arcname, payload in log_files.items():
                _add_tar_bytes(tar, arcname, payload)
    except Exception:
        with contextlib.suppress(OSError):
            target.unlink()
        raise
    with contextlib.suppress(OSError):
        os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
    return target


__all__ = [
    "collect_doctor",
    "create_support_bundle",
    "default_bundle_path",
    "render_doctor",
]
