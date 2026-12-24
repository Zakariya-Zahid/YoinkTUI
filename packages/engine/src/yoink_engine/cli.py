"""Yoink engine CLI: daemon, client commands, one-shot downloads, diagnostics."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import shlex
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any, TextIO

from yoink_engine import __version__
from yoink_engine.client import (
    EmbeddedEngineClient,
    EngineClient,
    RemoteEngineClient,
)
from yoink_engine.config import (
    AppConfig,
    ConfigError,
    default_config_path,
    load_config,
    to_toml,
    write_default_config,
)
from yoink_engine.daemon import EngineDaemon
from yoink_engine.diagnostics import collect_doctor, create_support_bundle, render_doctor
from yoink_engine.errors import DownloadError, EngineError
from yoink_engine.log import get_logger, setup_logging
from yoink_engine.protocol import error_to_dict
from yoink_engine.queue import DownloadPolicy, QueueItem
from yoink_engine.ytdlp import _build_cmd, parse_timecode
from yoink_engine.ytdlp import probe as probe_media

EXIT_SUCCESS = 0
EXIT_GENERAL = 1
EXIT_USAGE = 2
EXIT_DAEMON = 3
EXIT_PROTOCOL = 4
EXIT_NETWORK = 10
EXIT_AUTH = 11
EXIT_GEO = 12
EXIT_NOT_FOUND = 13
EXIT_DISK = 14
EXIT_DEPENDENCY = 15
EXIT_UNSUPPORTED = 16
EXIT_NO_STREAMS = 17
EXIT_CANCELLED = 130

_REASON_EXIT = {
    "network": EXIT_NETWORK,
    "auth": EXIT_AUTH,
    "geo": EXIT_GEO,
    "not_found": EXIT_NOT_FOUND,
    "disk": EXIT_DISK,
    "ffmpeg_missing": EXIT_DEPENDENCY,
    "unsupported": EXIT_UNSUPPORTED,
    "no_streams": EXIT_NO_STREAMS,
    "cancelled": EXIT_CANCELLED,
    "interrupted": EXIT_GENERAL,
    "invalid_params": EXIT_USAGE,
    "forbidden": EXIT_USAGE,
    "invalid_config": EXIT_USAGE,
    "invalid_request": EXIT_USAGE,
    "invalid_json": EXIT_USAGE,
    "message_too_large": EXIT_USAGE,
    "method_not_found": EXIT_USAGE,
    "handshake_required": EXIT_PROTOCOL,
    "unsupported_version": EXIT_PROTOCOL,
    "daemon_unavailable": EXIT_DAEMON,
    "connection_closed": EXIT_DAEMON,
    "busy": EXIT_DAEMON,
    "timeout": EXIT_NETWORK,
    "locked": EXIT_GENERAL,
    "invalid_state": EXIT_GENERAL,
    "unknown": EXIT_GENERAL,
}


def exit_code_for_error(exc: BaseException) -> int:
    if isinstance(exc, EngineError):
        return _REASON_EXIT.get(exc.reason, EXIT_GENERAL)
    if isinstance(exc, DownloadError):
        return _REASON_EXIT.get(exc.reason.value, EXIT_GENERAL)
    if isinstance(exc, ConfigError):
        return EXIT_USAGE
    if isinstance(exc, KeyboardInterrupt):
        return EXIT_CANCELLED
    return EXIT_GENERAL


def _error_payload(exc: BaseException) -> dict[str, str]:
    return error_to_dict(exc)


def _emit_json(data: dict[str, Any], out: TextIO) -> None:
    out.write(json.dumps(data, ensure_ascii=False) + "\n")
    out.flush()


def _print_error(exc: BaseException, *, as_json: bool, out: TextIO, err: TextIO) -> None:
    payload = _error_payload(exc)
    if as_json:
        _emit_json({"event": "error", "ok": False, "error": payload}, out)
    message = payload["message"]
    if payload["hint"]:
        message += f"\nHint: {payload['hint']}"
    if payload["action"]:
        message += f"\nNext: {payload['action']}"
    err.write(f"Error: {message}\n")
    err.flush()


def _common_options(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    default_config: Any = argparse.SUPPRESS if suppress else None
    default_false: Any = argparse.SUPPRESS if suppress else False
    parser.add_argument(
        "--config",
        type=Path,
        metavar="PATH",
        default=default_config,
        help="configuration file (default: ~/.config/yoinktui/config.toml)",
    )
    parser.add_argument(
        "--socket",
        metavar="PATH",
        default=argparse.SUPPRESS if suppress else None,
        help="override the local IPC socket/named-pipe endpoint",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=default_false,
        help="print machine-readable NDJSON",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        default=default_false,
        help="suppress human-readable progress and headers",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        default=default_false,
        help="enable verbose console and file logging",
    )
    parser.add_argument(
        "--no-log",
        action="store_true",
        default=default_false,
        dest="no_log",
        help="disable file logging for this invocation",
    )


def _add_id_command(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
    name: str,
    help_text: str,
) -> None:
    parser = subparsers.add_parser(name, help=help_text)
    _common_options(parser, suppress=True)
    parser.add_argument("id", metavar="ID", help="queue item id")


def _add_probe_parser(parser: argparse.ArgumentParser) -> None:
    _common_options(parser, suppress=True)
    parser.add_argument("url", metavar="URL", help="media URL to probe")
    parser.add_argument("--playlist", action="store_true", help="probe as a playlist")
    parser.add_argument("--playlist-items", metavar="ITEMS", help="playlist item selector")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yoink",
        description="Yoink local-first download engine, daemon, and client CLI.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    _common_options(parser)
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="run diagnostics and exit",
    )
    parser.add_argument(
        "--support-bundle",
        nargs="?",
        const="-",
        default=None,
        metavar="PATH",
        help="write a redacted tar.gz support bundle and exit",
    )
    parser.add_argument(
        "--print-config",
        action="store_true",
        help="print the effective config as TOML and exit",
    )
    parser.add_argument(
        "--write-default-config",
        action="store_true",
        help="write a default config file and exit",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    # serve -----------------------------------------------------------------
    serve = sub.add_parser("serve", help="run the local engine daemon in the foreground")
    _common_options(serve, suppress=True)
    serve.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
        help="override [logging].level for the daemon",
    )
    serve.add_argument(
        "--idle-timeout",
        type=float,
        default=900.0,
        metavar="SECONDS",
        help="disconnect idle clients after this many seconds (default: 900)",
    )

    # status ----------------------------------------------------------------
    status = sub.add_parser("status", help="show daemon, queue, and history status")
    _common_options(status, suppress=True)

    # probe -----------------------------------------------------------------
    probe = sub.add_parser("probe", help="probe media metadata without downloading")
    _add_probe_parser(probe)

    # queue -----------------------------------------------------------------
    queue = sub.add_parser("queue", help="manage the engine download queue")
    _common_options(queue, suppress=True)
    qsub = queue.add_subparsers(dest="queue_command", metavar="ACTION")
    q_list = qsub.add_parser("list", help="list queued items")
    _common_options(q_list, suppress=True)
    q_get = qsub.add_parser("get", help="show one queue item")
    _common_options(q_get, suppress=True)
    q_get.add_argument("id", metavar="ID")
    q_add = qsub.add_parser("add", help="probe and enqueue a URL")
    _common_options(q_add, suppress=True)
    q_add.add_argument("url", metavar="URL")
    q_add.add_argument("--mode", choices=("video", "vonly", "audio"))
    q_add.add_argument("--preset", metavar="NAME")
    q_add.add_argument("--title", metavar="TITLE")
    q_add.add_argument("--start", metavar="TIME", help="clip start (HH:MM:SS, MM:SS, seconds)")
    q_add.add_argument("--end", metavar="TIME", help="clip end")
    q_add.add_argument("--precise", action="store_true", help="precise clip cuts")
    q_add.add_argument("--wait", action="store_true", help="wait for the item to finish")
    q_add.add_argument("--timeout", type=float, default=3600.0, metavar="SECONDS")
    q_probe = qsub.add_parser("probe", help="probe media metadata")
    _add_probe_parser(q_probe)
    for action_name, action_help in (
        ("pause", "pause a running item"),
        ("resume", "resume a paused item"),
        ("cancel", "cancel a pending/running item"),
        ("retry", "retry a failed/cancelled/interrupted item"),
        ("remove", "remove an item from the queue"),
    ):
        _add_id_command(qsub, action_name, action_help)

    # top-level item control aliases ---------------------------------------
    for action_name, action_help in (
        ("pause", "pause a running item"),
        ("resume", "resume a paused item"),
        ("cancel", "cancel a pending/running item"),
        ("retry", "retry a failed/cancelled/interrupted item"),
        ("remove", "remove an item from the queue"),
    ):
        _add_id_command(sub, action_name, action_help)

    # history ---------------------------------------------------------------
    history = sub.add_parser("history", help="query download history")
    _common_options(history, suppress=True)
    hsub = history.add_subparsers(dest="history_command", metavar="ACTION")
    h_list = hsub.add_parser("list", help="list history records")
    _common_options(h_list, suppress=True)
    h_list.add_argument("--query", default="", metavar="TEXT")
    h_list.add_argument("--limit", type=int, default=100)
    h_list.add_argument("--offset", type=int, default=0)
    h_list.add_argument(
        "--status",
        choices=("running", "done", "failed", "cancelled", "interrupted"),
    )
    h_show = hsub.add_parser("show", help="show one history record")
    _common_options(h_show, suppress=True)
    h_show.add_argument("id", type=int, metavar="ID")
    h_stats = hsub.add_parser("stats", help="show history summary statistics")
    _common_options(h_stats, suppress=True)

    # one-shot download -----------------------------------------------------
    download = sub.add_parser(
        "download",
        help="download URL(s) via the engine (also available as 'yoink URL')",
    )
    _common_options(download, suppress=True)
    download.add_argument("urls", nargs="+", metavar="URL")
    download.add_argument("--mode", choices=("video", "vonly", "audio"))
    download.add_argument("--preset", metavar="NAME")
    download.add_argument("--title", metavar="TITLE")
    download.add_argument("--start", metavar="TIME")
    download.add_argument("--end", metavar="TIME")
    download.add_argument("--precise", action="store_true")
    download.add_argument("--dry-run", action="store_true")
    download.add_argument("--print-command", action="store_true")
    download.add_argument("--timeout", type=float, default=3600.0, metavar="SECONDS")

    # doctor / support-bundle subcommands ----------------------------------
    doctor = sub.add_parser("doctor", help="run diagnostics")
    _common_options(doctor, suppress=True)
    bundle = sub.add_parser("support-bundle", help="create a redacted support bundle")
    _common_options(bundle, suppress=True)
    bundle.add_argument("path", nargs="?", default=None, metavar="PATH")

    return parser


def _normalise_argv(argv: list[str]) -> list[str]:
    """Allow ``yoink <URL>`` as shorthand for ``yoink download <URL>``."""
    commands = {
        "serve",
        "status",
        "probe",
        "queue",
        "history",
        "download",
        "pause",
        "resume",
        "cancel",
        "retry",
        "remove",
        "doctor",
        "support-bundle",
    }
    value_options = {"--config", "--socket"}
    for index, token in enumerate(argv):
        if token in value_options:
            continue
        if index > 0 and argv[index - 1] in value_options:
            continue
        if token == "-":
            return ["download", *argv]
        if token.startswith("-"):
            continue
        if token in commands:
            return list(argv)
        if token.startswith(("http://", "https://")):
            return ["download", *argv]
        return list(argv)
    return list(argv)


def _load_cli_config(args: argparse.Namespace, *, log_level: str | None = None) -> AppConfig:
    cli: dict[str, Any] = {}
    if log_level:
        cli["log_level"] = log_level
    return load_config(getattr(args, "config", None), cli=cli)


def _setup_cli_logging(config: AppConfig, args: argparse.Namespace) -> None:
    setup_logging(
        config,
        verbose=bool(getattr(args, "verbose", False)),
        console=bool(getattr(args, "verbose", False)),
        enabled=False if getattr(args, "no_log", False) else None,
    )


def _require_daemon_client(
    args: argparse.Namespace,
    config: AppConfig,
    *,
    timeout: float = 300.0,
) -> RemoteEngineClient:
    client = RemoteEngineClient(
        socket_path=getattr(args, "socket", None),
        config=config,
        timeout=timeout,
        client_id="yoink-cli",
    )
    client.start()
    return client


def _open_one_shot_client(args: argparse.Namespace, config: AppConfig) -> EngineClient:
    """Use an already-running daemon if present, otherwise embed the engine."""
    remote = RemoteEngineClient(
        socket_path=getattr(args, "socket", None),
        config=config,
        timeout=300.0,
        connect_timeout=1.0,
        client_id="yoink-cli",
    )
    try:
        remote.start()
        return remote
    except EngineError as exc:
        remote.close()
        if exc.reason != "daemon_unavailable" or getattr(args, "socket", None):
            # An explicit --socket means attach-only; an implicit endpoint
            # falls back to an embedded one-shot engine when no daemon runs.
            raise
    embedded = EmbeddedEngineClient(config=config)
    embedded.start()
    return embedded


def _print_item(item: dict[str, Any], *, as_json: bool, out: TextIO) -> None:
    if as_json:
        _emit_json(item, out)
        return
    if "status" not in item and item.get("removed"):
        out.write(f"{item.get('id', '?')}  removed\n")
        out.flush()
        return
    line = (
        f"{item.get('id', '?')}  {str(item.get('status', '?')):<11}  "
        f"{item.get('title') or item.get('url') or ''}"
    )
    if item.get("error"):
        line += f"  ({item['error']})"
    out.write(line + "\n")
    out.flush()


def _print_history(record: dict[str, Any], *, as_json: bool, out: TextIO) -> None:
    if as_json:
        _emit_json(record, out)
        return
    line = (
        f"{record.get('id', '?'):>5}  {record.get('status', ''):<11}  "
        f"{record.get('title') or record.get('url') or ''}"
    )
    if record.get("path"):
        line += f"  -> {record['path']}"
    out.write(line + "\n")
    out.flush()


def _section_from_args(args: argparse.Namespace) -> dict[str, Any] | None:
    start = getattr(args, "start", None)
    end = getattr(args, "end", None)
    if start is None and end is None:
        return None
    try:
        start_value = parse_timecode(start) if start is not None else 0.0
        end_value = parse_timecode(end) if end is not None else None
    except ValueError as exc:
        raise EngineError(
            f"Invalid clip time: {exc}",
            code="invalid_params",
            reason="invalid_params",
        ) from exc
    if end_value is not None and end_value <= start_value:
        raise EngineError(
            "--end must be after --start",
            code="invalid_params",
            reason="invalid_params",
        )
    return {
        "start": start_value,
        "end": end_value,
        "precise": bool(getattr(args, "precise", False)),
    }


def _command_for_item(item: QueueItem) -> list[str]:
    return _build_cmd(
        item.url,
        item.selector,
        item.out_template,
        extract_audio=item.extract_audio,
        audio_format=item.audio_format,
        audio_quality=item.audio_quality,
        merge_format=item.merge_format,
        extra_args=item.extra_args,
        section=item.section,
        concurrent_fragments=item.concurrent_fragments,
        rate_limit=item.rate_limit,
        write_subtitles=item.write_subtitles,
        embed_metadata=item.embed_metadata,
        embed_thumbnail=item.embed_thumbnail,
        keep_original=item.keep_original,
    )


def _policy_from_args(config: AppConfig, args: argparse.Namespace) -> DownloadPolicy:
    preset_name = getattr(args, "preset", None)
    preset = None
    if preset_name:
        if preset_name not in config.presets:
            available = ", ".join(sorted(config.presets))
            raise EngineError(
                f"Unknown preset {preset_name!r}",
                code="not_found",
                reason="not_found",
                hint=f"Available presets: {available}",
            )
        preset = config.presets[preset_name]
    policy = DownloadPolicy.from_config(config, preset=preset)
    if getattr(args, "mode", None):
        policy = dataclasses.replace(policy, mode=args.mode)
    return policy


def _run_dry_or_print(
    args: argparse.Namespace,
    config: AppConfig,
    *,
    out: TextIO,
) -> int | None:
    if not (getattr(args, "dry_run", False) or getattr(args, "print_command", False)):
        return None
    if not getattr(args, "dry_run", False) and not getattr(args, "print_command", False):
        return None
    # ``--print-command`` combined with a real download is handled in the
    # one-shot path; only short-circuit when --dry-run is set.
    if not getattr(args, "dry_run", False):
        return None
    from yoink_engine.ytdlp import Section

    policy = _policy_from_args(config, args)
    section_data = _section_from_args(args)
    section = None
    if section_data is not None:
        section = Section(
            start=section_data["start"],
            end=section_data["end"],
            precise=section_data["precise"],
        )
    as_json = bool(getattr(args, "json", False))
    quiet = bool(getattr(args, "quiet", False))
    print_command = bool(getattr(args, "print_command", False))
    title = getattr(args, "title", None)
    exit_code = EXIT_SUCCESS
    for url in args.urls:
        try:
            media = probe_media(url, extra_args=config.ytdlp_args)
            from yoink_engine.service import media_info_to_dict

            info = _media_from_dict(media_info_to_dict(media))
            item = QueueItem.from_media(info, policy, section=section, title=title)
            cmd = _command_for_item(item)
            if print_command:
                out.write(shlex.join(cmd) + "\n")
                out.flush()
            if as_json:
                _emit_json(
                    {
                        "event": "dry_run",
                        "url": item.url,
                        "title": item.title,
                        "selector": item.selector,
                        "out_template": item.out_template,
                        "command": cmd,
                    },
                    out,
                )
            elif not quiet and not print_command:
                out.write(f"[dry-run] URL:      {item.url}\n")
                out.write(f"[dry-run] Title:    {item.title}\n")
                out.write(f"[dry-run] Format:   {item.selector}\n")
                out.write(f"[dry-run] Output:   {item.out_template}\n")
                out.flush()
        except BaseException as exc:  # noqa: BLE001 - mapped to exit codes
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            _print_error(exc, as_json=as_json, out=out, err=sys.stderr)
            if exit_code == EXIT_SUCCESS:
                exit_code = exit_code_for_error(exc)
    return exit_code


def _media_from_dict(data: dict[str, Any]) -> Any:
    from yoink_engine.models import MediaInfo

    # ``MediaInfo`` accepts the same normalized shape as protocol media data.
    return MediaInfo.from_dict(
        {
            **data,
            "formats": data.get("video_formats", []) + data.get("audio_formats", []),
        }
    )


class _OneShotReporter:
    """Collect/stream engine events for one-shot CLI downloads."""

    def __init__(self, *, as_json: bool, quiet: bool, out: TextIO) -> None:
        self.as_json = as_json
        self.quiet = quiet
        self.out = out
        self._lock = threading.Lock()
        self._events: list[dict[str, Any]] = []
        self._item_ids: set[str] = set()
        self._terminal_items: set[str] = set()
        self._printed_seqs: set[int] = set()
        self._last_progress = 0.0

    def record(self, envelope: dict[str, Any]) -> None:
        with self._lock:
            seq = envelope.get("seq")
            if isinstance(seq, int) and seq in self._printed_seqs:
                return
            data = envelope.get("data") or {}
            item_id = data.get("id") if isinstance(data, dict) else None
            if item_id in self._item_ids:
                self._emit_locked(envelope)
            else:
                self._events.append(envelope)
                if len(self._events) > 10_000:
                    del self._events[: len(self._events) - 10_000]

    def register(self, item_ids: list[str]) -> None:
        with self._lock:
            self._item_ids.update(item_ids)
            remaining: list[dict[str, Any]] = []
            for envelope in self._events:
                data = envelope.get("data") or {}
                if isinstance(data, dict) and data.get("id") in self._item_ids:
                    self._emit_locked(envelope)
                else:
                    remaining.append(envelope)
            self._events = remaining

    def flush(self) -> None:
        with self._lock:
            # Emit any remaining buffered events for our items.
            for envelope in list(self._events):
                data = envelope.get("data") or {}
                if isinstance(data, dict) and data.get("id") in self._item_ids:
                    self._emit_locked(envelope)
                    self._events.remove(envelope)

    def ensure_terminal(self, item_id: str, data: dict[str, Any]) -> None:
        """Emit a terminal event if it was missed before a snapshot wait returned."""
        with self._lock:
            if item_id in self._terminal_items:
                return
            status = str(data.get("status") or "")
            if status == "done":
                event = "done"
            elif status in ("failed", "interrupted"):
                event = "failed"
            elif status == "cancelled":
                event = "cancelled"
            else:
                return
            payload = dict(data)
            if event == "done" and not payload.get("path") and payload.get("output_path"):
                payload["path"] = payload["output_path"]
            self._emit_locked({"event": event, "data": payload})

    def _emit_locked(self, envelope: dict[str, Any]) -> None:
        seq = envelope.get("seq")
        if isinstance(seq, int):
            if seq in self._printed_seqs:
                return
            self._printed_seqs.add(seq)
        event = str(envelope.get("event") or "")
        data = envelope.get("data") or {}
        if not isinstance(data, dict):
            data = {}
        item_id = data.get("id")
        if event in ("done", "failed", "cancelled") and isinstance(item_id, str):
            if item_id in self._terminal_items:
                return
            self._terminal_items.add(item_id)
        if self.as_json:
            payload = {"event": event, **data}
            if isinstance(seq, int):
                payload["seq"] = seq
            _emit_json(payload, self.out)
            return
        if self.quiet:
            return
        title = data.get("title") or data.get("url") or data.get("id") or ""
        if event == "queued":
            self.out.write(f"[yoink] Queued: {title}\n")
            self.out.flush()
        elif event == "started":
            self.out.write(f"[yoink] Starting: {title}\n")
            self.out.flush()
        elif event == "progress":
            now = time.monotonic()
            if now - self._last_progress >= 0.5:
                self._last_progress = now
                downloaded = data.get("downloaded")
                total = data.get("total")
                if total:
                    pct = min(100.0, max(0.0, float(downloaded or 0) / float(total) * 100.0))
                    self.out.write(f"\r[download] {pct:5.1f}% {title}")
                    self.out.flush()
        elif event == "postprocess":
            section = data.get("section") or "Processing"
            self.out.write(f"\n[postprocess] {section}...\n")
            self.out.flush()
        elif event == "done":
            path = data.get("path") or ""
            self.out.write(f"\n[yoink] Completed: {path or title}\n")
            self.out.flush()
        elif event in ("failed", "cancelled"):
            detail = data.get("error") or data.get("reason") or ""
            self.out.write(f"\n[yoink] {event.capitalize()}: {title} {detail}\n")
            self.out.flush()


def _collect_download_urls(raw_urls: list[str], *, stream: TextIO | None = None) -> list[str]:
    urls: list[str] = []
    source = stream or sys.stdin
    for raw in raw_urls:
        text = raw.strip()
        if not text:
            continue
        if text == "-":
            for line in source:
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    urls.append(stripped)
        else:
            urls.append(text)
    return urls


def _run_one_shot(args: argparse.Namespace, config: AppConfig, out: TextIO) -> int:
    urls = _collect_download_urls(list(args.urls))
    if not urls:
        raise EngineError(
            "No URLs provided",
            code="invalid_params",
            reason="invalid_params",
            hint="Pass a URL, or '-' to read URLs from stdin.",
        )
    args = argparse.Namespace(**{**vars(args), "urls": urls})
    dry_result = _run_dry_or_print(args, config, out=out)
    if dry_result is not None:
        return dry_result
    as_json = bool(getattr(args, "json", False))
    quiet = bool(getattr(args, "quiet", False))
    print_command = bool(getattr(args, "print_command", False))
    section = _section_from_args(args)
    title = getattr(args, "title", None)
    timeout = float(getattr(args, "timeout", 3600.0))
    reporter = _OneShotReporter(as_json=as_json, quiet=quiet, out=out)
    client: EngineClient | None = None
    enqueued: list[str] = []
    terminal: dict[str, dict[str, Any]] = {}
    try:
        client = _open_one_shot_client(args, config)
        client.add_event_listener(reporter.record)
        if print_command:
            # Build commands locally from probe data, matching legacy behavior.
            from yoink_engine.service import media_info_to_dict

            policy = _policy_from_args(config, args)
            from yoink_engine.ytdlp import Section

            section_obj = (
                None
                if section is None
                else Section(
                    start=float(section["start"]),
                    end=(float(section["end"]) if section.get("end") is not None else None),
                    precise=bool(section.get("precise", False)),
                )
            )
            for url in args.urls:
                media = probe_media(url, extra_args=config.ytdlp_args)
                planned_item = QueueItem.from_media(
                    _media_from_dict(media_info_to_dict(media)),
                    policy,
                    section=section_obj,
                    title=title,
                )
                out.write(shlex.join(_command_for_item(planned_item)) + "\n")
            out.flush()
        for url in args.urls:
            queued_item = client.enqueue(
                url,
                mode=getattr(args, "mode", None),
                preset=getattr(args, "preset", None),
                title=title,
                section=section,
            )
            enqueued.append(str(queued_item["id"]))
            reporter.register(enqueued)
            if not as_json and not quiet:
                # Human output is emitted through events; no duplicate line.
                pass
        reporter.flush()
        exit_code = EXIT_SUCCESS
        for item_id in enqueued:
            try:
                data = client.wait_for_item(item_id, timeout=timeout)
            except KeyboardInterrupt:
                with contextlib.suppress(Exception):
                    client.cancel(item_id)
                return EXIT_CANCELLED
            except EngineError as exc:
                if exc.reason == "timeout":
                    with contextlib.suppress(Exception):
                        client.cancel(item_id)
                _print_error(exc, as_json=as_json, out=out, err=sys.stderr)
                if exit_code == EXIT_SUCCESS:
                    exit_code = exit_code_for_error(exc)
                continue
            reporter.flush()
            reporter.ensure_terminal(item_id, data)
            terminal[item_id] = data
            status = str(data.get("status") or "")
            if status == "failed":
                reason = str(data.get("reason") or "unknown")
                message = str(data.get("error") or "Download failed")
                if as_json:
                    # The failed event itself is already emitted; avoid a
                    # duplicate synthetic event but keep stderr useful.
                    sys.stderr.write(f"Error: {message}\n")
                    sys.stderr.flush()
                else:
                    sys.stderr.write(f"Error: {message}\n")
                    sys.stderr.flush()
                if exit_code == EXIT_SUCCESS:
                    exit_code = _REASON_EXIT.get(reason, EXIT_GENERAL)
            elif status == "cancelled":
                if exit_code == EXIT_SUCCESS:
                    exit_code = EXIT_CANCELLED
        return exit_code
    except BaseException as exc:  # noqa: BLE001 - mapped to exit codes
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            return EXIT_CANCELLED if isinstance(exc, KeyboardInterrupt) else EXIT_SUCCESS
        _print_error(exc, as_json=as_json, out=out, err=sys.stderr)
        return exit_code_for_error(exc)
    finally:
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()


def _serve(args: argparse.Namespace) -> int:
    try:
        config = _load_cli_config(args, log_level=getattr(args, "log_level", None))
    except ConfigError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return EXIT_USAGE
    _setup_cli_logging(config, args)
    logger = get_logger("cli")
    logger.info("starting yoink daemon")
    daemon = EngineDaemon(
        config,
        socket_path=getattr(args, "socket", None),
        idle_timeout=float(getattr(args, "idle_timeout", 900.0)),
    )
    previous_handlers: dict[int, Any] = {}

    def _interrupt(signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    for signame in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, signame, None)
        if sig is None:
            continue
        try:
            previous_handlers[sig] = signal.signal(sig, _interrupt)
        except (ValueError, OSError):
            continue
    try:
        daemon.serve_forever()
        return EXIT_SUCCESS
    except KeyboardInterrupt:
        with contextlib.suppress(Exception):
            daemon.request_shutdown()
        return EXIT_SUCCESS
    except (EngineError, DownloadError) as exc:
        _print_error(exc, as_json=False, out=sys.stdout, err=sys.stderr)
        return exit_code_for_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("daemon failed")
        sys.stderr.write(f"Error: {exc}\n")
        return EXIT_GENERAL
    finally:
        for sig, handler in previous_handlers.items():
            with contextlib.suppress(Exception):
                signal.signal(sig, handler)


def _run_doctor_command(args: argparse.Namespace) -> int:
    try:
        config = _load_cli_config(args)
    except ConfigError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return EXIT_USAGE
    report = collect_doctor(
        getattr(args, "config", None),
        socket_path=getattr(args, "socket", None),
        config=config,
    )
    ok = bool(report.get("dependencies_ok")) and bool(
        report.get("download_dir", {}).get("writable")
    )
    if getattr(args, "json", False):
        _emit_json(report, sys.stdout)
    else:
        print(render_doctor(report))
    return EXIT_SUCCESS if ok else EXIT_GENERAL


def _run_support_bundle(args: argparse.Namespace, path: str | None) -> int:
    try:
        config = _load_cli_config(args)
        output = None if path in (None, "", "-") else Path(path)
        target = create_support_bundle(
            output,
            config_path=getattr(args, "config", None),
            socket_path=getattr(args, "socket", None),
            config=config,
        )
    except (ConfigError, OSError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return EXIT_GENERAL
    if getattr(args, "json", False):
        _emit_json({"path": str(target)}, sys.stdout)
    else:
        print(str(target))
    return EXIT_SUCCESS


def _handle_probe(args: argparse.Namespace, config: AppConfig, out: TextIO) -> int:
    as_json = bool(getattr(args, "json", False))
    try:
        client = _require_daemon_client(args, config)
        try:
            result = client.probe(
                args.url,
                playlist=bool(getattr(args, "playlist", False)),
                playlist_items=getattr(args, "playlist_items", None),
            )
        finally:
            client.close()
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        _print_error(exc, as_json=as_json, out=out, err=sys.stderr)
        return exit_code_for_error(exc)
    if as_json:
        _emit_json(result, out)
    else:
        title = result.get("title", "")
        out.write(f"Title: {title}\n")
        if result.get("uploader"):
            out.write(f"Uploader: {result['uploader']}\n")
        if result.get("duration") is not None:
            out.write(f"Duration: {result['duration']}s\n")
        if "entries" in result:
            out.write(f"Entries: {len(result['entries'])}\n")
            for entry in result["entries"]:
                out.write(f"  - {entry.get('title', '')} ({entry.get('url', '')})\n")
        else:
            out.write(f"Video formats: {len(result.get('video_formats', []))}\n")
            out.write(f"Audio formats: {len(result.get('audio_formats', []))}\n")
        out.flush()
    return EXIT_SUCCESS


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``yoink`` CLI."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = _build_parser()
    args = parser.parse_args(_normalise_argv(raw_argv))
    out = sys.stdout

    if getattr(args, "write_default_config", False):
        target = getattr(args, "config", None) or default_config_path()
        try:
            path = write_default_config(target)
        except FileExistsError:
            target = getattr(args, "config", None) or default_config_path()
            sys.stdout.write(f"Config already exists: {target}\n")
            return EXIT_GENERAL
        except OSError as exc:
            sys.stderr.write(f"Error: could not write config: {exc}\n")
            return EXIT_GENERAL
        sys.stdout.write(f"Wrote {path}\n")
        return EXIT_SUCCESS

    if getattr(args, "print_config", False):
        try:
            config = _load_cli_config(args)
        except ConfigError as exc:
            _print_error(
                exc,
                as_json=bool(getattr(args, "json", False)),
                out=out,
                err=sys.stderr,
            )
            return EXIT_USAGE
        sys.stdout.write(to_toml(config))
        for warning in config.warnings:
            sys.stderr.write(f"warning: {warning}\n")
        return EXIT_SUCCESS

    if getattr(args, "doctor", False) or args.command == "doctor":
        return _run_doctor_command(args)
    top_bundle = getattr(args, "support_bundle", None)
    if top_bundle is not None or args.command == "support-bundle":
        bundle_path: str | None = (
            top_bundle if top_bundle is not None else getattr(args, "path", None)
        )
        return _run_support_bundle(args, bundle_path)

    if args.command == "serve":
        return _serve(args)

    try:
        config = _load_cli_config(args)
    except ConfigError as exc:
        _print_error(exc, as_json=bool(getattr(args, "json", False)), out=out, err=sys.stderr)
        return EXIT_USAGE
    _setup_cli_logging(config, args)
    as_json = bool(getattr(args, "json", False))
    quiet = bool(getattr(args, "quiet", False))

    if args.command is None:
        parser.print_help(out)
        return EXIT_USAGE

    if args.command == "download":
        try:
            return _run_one_shot(args, config, out)
        except BaseException as exc:  # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                return EXIT_CANCELLED if isinstance(exc, KeyboardInterrupt) else EXIT_SUCCESS
            _print_error(exc, as_json=as_json, out=out, err=sys.stderr)
            return exit_code_for_error(exc)

    try:
        if args.command == "probe":
            return _handle_probe(args, config, out)

        if args.command == "queue":
            subcommand = getattr(args, "queue_command", None)
            if not subcommand:
                sys.stderr.write(
                    "Error: specify a queue action "
                    "(list, get, add, probe, pause, resume, cancel, retry, remove).\n"
                )
                return EXIT_USAGE
            if subcommand == "probe":
                return _handle_probe(args, config, out)
            client = _require_daemon_client(args, config)
            try:
                if subcommand == "list":
                    items = client.queue_list()
                    if as_json:
                        _emit_json({"items": items}, out)
                    elif not quiet:
                        for item in items:
                            _print_item(item, as_json=False, out=out)
                        if not items:
                            out.write("Queue is empty.\n")
                    return EXIT_SUCCESS
                if subcommand == "get":
                    item = client.queue_get(args.id)
                    _print_item(item, as_json=as_json, out=out)
                    return EXIT_SUCCESS
                if subcommand == "add":
                    section = _section_from_args(args)
                    item = client.enqueue(
                        args.url,
                        mode=getattr(args, "mode", None),
                        preset=getattr(args, "preset", None),
                        title=getattr(args, "title", None),
                        section=section,
                    )
                    if getattr(args, "wait", False):
                        item = client.wait_for_item(
                            str(item["id"]), timeout=float(getattr(args, "timeout", 3600.0))
                        )
                    _print_item(item, as_json=as_json, out=out)
                    if item.get("status") == "failed":
                        reason = str(item.get("reason") or "unknown")
                        return _REASON_EXIT.get(reason, EXIT_GENERAL)
                    if item.get("status") == "cancelled":
                        return EXIT_CANCELLED
                    return EXIT_SUCCESS
                if subcommand in ("pause", "resume", "cancel", "retry", "remove"):
                    method = getattr(client, subcommand)
                    result = method(args.id)
                    if as_json:
                        _emit_json(result, out)
                    elif not quiet:
                        _print_item(result, as_json=False, out=out)
                    return EXIT_SUCCESS
            finally:
                client.close()

        if args.command in ("pause", "resume", "cancel", "retry", "remove"):
            client = _require_daemon_client(args, config)
            try:
                method = getattr(client, args.command)
                result = method(args.id)
                if as_json:
                    _emit_json(result, out)
                elif not quiet:
                    _print_item(result, as_json=False, out=out)
                return EXIT_SUCCESS
            finally:
                client.close()

        if args.command == "status":
            client = _require_daemon_client(args, config)
            try:
                status = client.status()
            finally:
                client.close()
            if as_json:
                _emit_json(status, out)
            else:
                daemon = status.get("daemon", {})
                out.write(
                    f"engine {status.get('engine_version', '?')} "
                    f"(protocol v{status.get('protocol_version', '?')})\n"
                )
                out.write(f"daemon pid {daemon.get('pid', '?')} at {daemon.get('socket', '?')}\n")
                out.write(f"queue items: {status.get('queue_count', 0)}\n")
                stats = status.get("history", {})
                out.write(
                    "history: "
                    f"{stats.get('total', 0)} total, {stats.get('done', 0)} done, "
                    f"{stats.get('failed', 0)} failed\n"
                )
                out.flush()
            return EXIT_SUCCESS

        if args.command == "history":
            subcommand = getattr(args, "history_command", None)
            if not subcommand:
                sys.stderr.write("Error: specify a history action (list, show, stats).\n")
                return EXIT_USAGE
            client = _require_daemon_client(args, config)
            try:
                if subcommand == "list":
                    records = client.history_list(
                        query=getattr(args, "query", ""),
                        limit=getattr(args, "limit", 100),
                        offset=getattr(args, "offset", 0),
                        status=getattr(args, "status", None),
                    )
                    if as_json:
                        _emit_json({"items": records}, out)
                    elif not quiet:
                        for record in records:
                            _print_history(record, as_json=False, out=out)
                        if not records:
                            out.write("No history records.\n")
                    return EXIT_SUCCESS
                if subcommand == "show":
                    record = client.history_get(int(args.id))
                    if as_json:
                        _emit_json(record, out)
                    else:
                        for key, value in record.items():
                            out.write(f"{key}: {value}\n")
                        out.flush()
                    return EXIT_SUCCESS
                if subcommand == "stats":
                    stats = client.history_stats()
                    if as_json:
                        _emit_json(stats, out)
                    else:
                        for key, value in stats.items():
                            out.write(f"{key}: {value}\n")
                        out.flush()
                    return EXIT_SUCCESS
            finally:
                client.close()
    except BaseException as exc:  # noqa: BLE001 - map to exit codes
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            if isinstance(exc, KeyboardInterrupt):
                return EXIT_CANCELLED
            raise
        _print_error(exc, as_json=as_json, out=out, err=sys.stderr)
        return exit_code_for_error(exc)
    parser.print_help(out)
    return EXIT_USAGE


def daemon_main(argv: list[str] | None = None) -> int:
    """Entry point for the optional ``yoinkd`` alias."""
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--version" in raw:
        sys.stdout.write(f"yoinkd {__version__}\n")
        return EXIT_SUCCESS
    return main(["serve", *raw])


__all__ = [
    "EXIT_AUTH",
    "EXIT_CANCELLED",
    "EXIT_DAEMON",
    "EXIT_DEPENDENCY",
    "EXIT_DISK",
    "EXIT_GENERAL",
    "EXIT_GEO",
    "EXIT_NETWORK",
    "EXIT_NOT_FOUND",
    "EXIT_NO_STREAMS",
    "EXIT_PROTOCOL",
    "EXIT_SUCCESS",
    "EXIT_UNSUPPORTED",
    "EXIT_USAGE",
    "daemon_main",
    "exit_code_for_error",
    "main",
]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
