"""Versioned local NDJSON protocol: envelopes, validation, and errors.

Every request, response, and event is one UTF-8 JSON object per line.  The
contract is documented in ``docs/contracts/local-protocol.md`` and exercised
by ``tests/engine/test_protocol.py`` and ``tests/engine/test_ipc.py``.

Security boundary: parameters are validated against a strict allowlist so the
local RPC surface can never pass raw yt-dlp arguments, cookie paths, or output
path overrides.  Media URLs must be HTTP(S).
"""

from __future__ import annotations

import json
import math
from typing import Any
from urllib.parse import urlparse

from yoink_engine.config import MODES, ConfigError
from yoink_engine.errors import DownloadError, EngineError
from yoink_engine.log import redact_text

PROTOCOL_VERSION = 1
PROTOCOL_MINOR = 0
MAX_LINE_BYTES = 1_048_576
MAX_REQUEST_ID_LEN = 128
MAX_URL_LEN = 4096
MAX_TITLE_LEN = 500
DEFAULT_MAX_CLIENTS = 32
DEFAULT_MAX_OUTBOUND_EVENTS = 256
DEFAULT_MESSAGE_TIMEOUT = 30.0
DEFAULT_IDLE_TIMEOUT = 900.0

QUEUE_METHODS = frozenset(
    {
        "queue.enqueue",
        "queue.list",
        "queue.get",
    }
)
ITEM_METHODS = frozenset(
    {
        "item.pause",
        "item.resume",
        "item.cancel",
        "item.retry",
        "item.remove",
    }
)
HISTORY_METHODS = frozenset({"history.list", "history.get", "history.stats"})
KNOWN_METHODS = (
    frozenset(
        {
            "hello",
            "probe",
            "snapshot",
            "daemon.shutdown",
            "daemon.status",
        }
    )
    | QUEUE_METHODS
    | ITEM_METHODS
    | HISTORY_METHODS
)

FORBIDDEN_PARAM_KEYS = frozenset(
    {
        "extra_args",
        "extra_arg",
        "ytdlp_args",
        "yt_dlp_args",
        "yt-dlp-arg",
        "ytdlp_arg",
        "yt_dlp_arg",
        "args",
        "output_dir",
        "download_dir",
        "out_template",
        "output_template",
        "cookies",
        "cookies_file",
        "cookie_path",
        "cookies_from_browser",
        "proxy",
        "shell",
        "command",
        "executable",
    }
)
FORBIDDEN_PREFIXES = ("ytdlp", "yt_dlp", "yt-dlp")

HISTORY_STATUSES = frozenset({"running", "done", "failed", "cancelled", "interrupted"})


def _err(
    message: str,
    *,
    code: str,
    reason: str | None = None,
    hint: str = "",
    action: str = "",
) -> EngineError:
    return EngineError(message, code=code, reason=reason or code, hint=hint, action=action)


def parse_line(raw: bytes | str) -> dict[str, Any]:
    """Decode one protocol line, enforcing the maximum line size."""
    if isinstance(raw, bytes):
        if len(raw) > MAX_LINE_BYTES:
            raise _err(
                f"Message exceeds the {MAX_LINE_BYTES}-byte limit",
                code="message_too_large",
                reason="invalid_request",
            )
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise _err("Message is not valid UTF-8", code="invalid_json") from exc
    else:
        text = raw
        if len(text.encode("utf-8", errors="replace")) > MAX_LINE_BYTES:
            raise _err(
                f"Message exceeds the {MAX_LINE_BYTES}-byte limit",
                code="message_too_large",
                reason="invalid_request",
            )

    def _reject_constant(token: str) -> Any:
        raise ValueError(f"invalid JSON constant {token}")

    try:
        value = json.loads(text, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise _err(f"Malformed JSON: {exc.msg}", code="invalid_json") from exc
    except (ValueError, RecursionError) as exc:
        raise _err(f"Malformed JSON: {exc}", code="invalid_json") from exc
    if not isinstance(value, dict):
        raise _err("Protocol message must be a JSON object", code="invalid_request")
    return value


def extract_request_id(raw: Any) -> str | None:
    if isinstance(raw, dict):
        value = raw.get("id")
        if isinstance(value, str) and 0 < len(value) <= MAX_REQUEST_ID_LEN:
            return value
    return None


def validate_request(raw: Any) -> dict[str, Any]:
    """Validate an already-parsed request envelope and params.

    Returns ``{"id", "method", "params"}`` with validated, cleaned params.
    Raises :class:`EngineError` with a stable code/reason on failure.
    """
    if not isinstance(raw, dict):
        raise _err("Protocol message must be a JSON object", code="invalid_request")
    if "v" not in raw:
        raise _err(
            "Request is missing protocol version field 'v'",
            code="invalid_request",
            reason="unsupported_version",
            hint=f"This engine speaks protocol v{PROTOCOL_VERSION}.",
        )
    version = raw.get("v")
    if isinstance(version, bool) or not isinstance(version, int):
        raise _err("Protocol version 'v' must be an integer", code="unsupported_version")
    if version != PROTOCOL_VERSION:
        raise _err(
            f"Unsupported protocol version {version}; this engine speaks v{PROTOCOL_VERSION}",
            code="unsupported_version",
            reason="unsupported_version",
            hint="Install matching client and engine versions.",
            action="Upgrade Yoink or use a compatible client.",
        )
    request_id = raw.get("id")
    if not isinstance(request_id, str) or not request_id or len(request_id) > MAX_REQUEST_ID_LEN:
        raise _err(
            f"Request 'id' must be a string of 1-{MAX_REQUEST_ID_LEN} characters",
            code="invalid_request",
        )
    method = raw.get("method")
    if not isinstance(method, str) or not method or len(method) > 64:
        raise _err("Request 'method' must be a non-empty string", code="invalid_request")
    params = raw.get("params", {})
    if not isinstance(params, dict):
        raise _err("Request 'params' must be a JSON object", code="invalid_params")
    cleaned = validate_params(method, params)
    return {"id": request_id, "method": method, "params": cleaned}


def _check_keys(method: str, params: dict[str, Any], allowed: set[str]) -> None:
    for key in params:
        lowered = str(key).lower()
        if lowered in FORBIDDEN_PARAM_KEYS or lowered.startswith(FORBIDDEN_PREFIXES):
            raise _err(
                f"Parameter {key!r} is not allowed over the local protocol",
                code="forbidden",
                reason="forbidden",
                hint="Raw yt-dlp arguments, cookies, proxies, and output paths are "
                "configured locally, not sent over RPC.",
                action="Edit the engine config file and restart the daemon.",
            )
        if key not in allowed:
            raise _err(
                f"Unknown parameter {key!r} for {method}",
                code="invalid_params",
                reason="invalid_params",
            )


def _validate_url(value: Any) -> str:
    if not isinstance(value, str):
        raise _err("'url' must be a string", code="invalid_params")
    url = value.strip()
    if not url or len(url) > MAX_URL_LEN:
        raise _err(f"'url' must be 1-{MAX_URL_LEN} characters", code="invalid_params")
    if any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise _err("'url' contains whitespace or control characters", code="invalid_params")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise _err(
            "'url' must be an http:// or https:// URL",
            code="invalid_params",
            hint="Only HTTP(S) media URLs are accepted over the protocol.",
        )
    return url


def _validate_section(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _err("'section' must be an object or null", code="invalid_params")
    unknown = set(value) - {"start", "end", "precise"}
    if unknown:
        raise _err(f"Unknown section keys: {', '.join(sorted(unknown))}", code="invalid_params")
    start = value.get("start", 0.0)
    end = value.get("end")
    precise = value.get("precise", False)
    if isinstance(start, bool) or not isinstance(start, (int, float)):
        raise _err("'section.start' must be a number", code="invalid_params")
    start_f = float(start)
    if not math.isfinite(start_f) or start_f < 0:
        raise _err("'section.start' must be a finite number >= 0", code="invalid_params")
    end_f: float | None = None
    if end is not None:
        if isinstance(end, bool) or not isinstance(end, (int, float)):
            raise _err("'section.end' must be a number or null", code="invalid_params")
        end_f = float(end)
        if not math.isfinite(end_f) or end_f <= start_f:
            raise _err("'section.end' must be greater than start", code="invalid_params")
    if not isinstance(precise, bool):
        raise _err("'section.precise' must be a boolean", code="invalid_params")
    return {"start": start_f, "end": end_f, "precise": precise}


def validate_params(method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Validate and clean params for a protocol method."""
    if method == "hello":
        _check_keys(method, params, {"client_id", "subscribe"})
        cleaned: dict[str, Any] = {}
        client_id = params.get("client_id", "")
        if not isinstance(client_id, str) or len(client_id) > 128:
            raise _err("'client_id' must be a string <= 128 characters", code="invalid_params")
        cleaned["client_id"] = client_id
        subscribe = params.get("subscribe", True)
        if not isinstance(subscribe, bool):
            raise _err("'subscribe' must be a boolean", code="invalid_params")
        cleaned["subscribe"] = subscribe
        return cleaned

    if method == "probe":
        _check_keys(method, params, {"url", "playlist", "playlist_items"})
        if "url" not in params:
            raise _err("Missing required parameter 'url'", code="invalid_params")
        probe_params: dict[str, Any] = {"url": _validate_url(params["url"])}
        playlist = params.get("playlist", False)
        if not isinstance(playlist, bool):
            raise _err("'playlist' must be a boolean", code="invalid_params")
        probe_params["playlist"] = playlist
        items = params.get("playlist_items")
        if items is not None:
            if not isinstance(items, str) or not items.strip() or len(items) > 200:
                raise _err("'playlist_items' must be a short string", code="invalid_params")
            probe_params["playlist_items"] = items.strip()
        return probe_params

    if method == "queue.enqueue":
        _check_keys(method, params, {"url", "mode", "preset", "title", "section"})
        if "url" not in params:
            raise _err("Missing required parameter 'url'", code="invalid_params")
        enqueue_params: dict[str, Any] = {"url": _validate_url(params["url"])}
        mode = params.get("mode")
        if mode is not None:
            if not isinstance(mode, str) or mode not in MODES:
                raise _err(
                    f"'mode' must be one of {', '.join(MODES)}",
                    code="invalid_params",
                )
            enqueue_params["mode"] = mode
        preset = params.get("preset")
        if preset is not None:
            if not isinstance(preset, str) or not preset or len(preset) > 64:
                raise _err("'preset' must be a preset name", code="invalid_params")
            enqueue_params["preset"] = preset
        title = params.get("title")
        if title is not None:
            if not isinstance(title, str) or len(title) > MAX_TITLE_LEN:
                raise _err(
                    f"'title' must be a string <= {MAX_TITLE_LEN} chars", code="invalid_params"
                )
            enqueue_params["title"] = title
        section = _validate_section(params.get("section"))
        if section is not None:
            enqueue_params["section"] = section
        return enqueue_params

    if method == "queue.list":
        _check_keys(method, params, set())
        return {}

    if method == "queue.get" or method in ITEM_METHODS:
        _check_keys(method, params, {"id"})
        item_id = params.get("id")
        if not isinstance(item_id, str) or not item_id or len(item_id) > 128:
            raise _err("'id' must be a non-empty string", code="invalid_params")
        return {"id": item_id}

    if method == "history.list":
        _check_keys(method, params, {"query", "limit", "offset", "status"})
        history_params: dict[str, Any] = {}
        query = params.get("query", "")
        if not isinstance(query, str) or len(query) > 200:
            raise _err("'query' must be a string <= 200 characters", code="invalid_params")
        history_params["query"] = query
        limit = params.get("limit", 100)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise _err("'limit' must be an integer between 1 and 1000", code="invalid_params")
        history_params["limit"] = limit
        offset = params.get("offset", 0)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise _err("'offset' must be an integer >= 0", code="invalid_params")
        history_params["offset"] = offset
        status = params.get("status")
        if status is not None:
            if not isinstance(status, str) or status not in HISTORY_STATUSES:
                raise _err(
                    f"'status' must be one of {', '.join(sorted(HISTORY_STATUSES))}",
                    code="invalid_params",
                )
            history_params["status"] = status
        return history_params

    if method == "history.get":
        _check_keys(method, params, {"id"})
        record_id = params.get("id")
        if isinstance(record_id, bool) or not isinstance(record_id, int) or record_id < 1:
            raise _err("'id' must be a positive integer", code="invalid_params")
        return {"id": record_id}

    if method == "history.stats":
        _check_keys(method, params, set())
        return {}

    if method in ("snapshot", "daemon.shutdown", "daemon.status"):
        _check_keys(method, params, set())
        return {}

    raise _err(
        f"Unknown method {method!r}",
        code="method_not_found",
        reason="method_not_found",
    )


def error_to_dict(exc: BaseException) -> dict[str, str]:
    if isinstance(exc, EngineError):
        return {
            "code": exc.code,
            "reason": exc.reason,
            "message": redact_text(exc.message),
            "hint": redact_text(exc.hint),
            "action": redact_text(exc.action),
        }
    if isinstance(exc, DownloadError):
        return {
            "code": exc.reason.value,
            "reason": exc.reason.value,
            "message": redact_text(exc.message),
            "hint": redact_text(exc.hint),
            "action": redact_text(exc.action),
        }
    if isinstance(exc, ConfigError):
        return {
            "code": "invalid_config",
            "reason": "invalid_config",
            "message": redact_text(str(exc)),
            "hint": "Check the engine configuration file.",
            "action": "Run 'yoink --doctor'.",
        }
    return {
        "code": "internal",
        "reason": "unknown",
        "message": redact_text(str(exc) or exc.__class__.__name__),
        "hint": "Inspect the engine log for details.",
        "action": "Run 'yoink --support-bundle' when reporting a bug.",
    }


def ok_response(request_id: str, result: Any) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "id": request_id, "ok": True, "result": result}


def error_response(
    request_id: str | None,
    error: EngineError | BaseException | dict[str, str],
) -> dict[str, Any]:
    if isinstance(error, dict):
        detail = {
            str(k): (redact_text(str(v)) if k in {"message", "hint", "action"} else str(v))
            for k, v in error.items()
        }
    else:
        detail = error_to_dict(error)
    return {"v": PROTOCOL_VERSION, "id": request_id, "ok": False, "error": detail}


def event_envelope(event: str, data: dict[str, Any], seq: int | None = None) -> dict[str, Any]:
    envelope: dict[str, Any] = {"v": PROTOCOL_VERSION, "event": event, "data": data}
    if seq is not None:
        envelope["seq"] = seq
    return envelope


def encode_message(message: dict[str, Any]) -> bytes:
    return (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


__all__ = [
    "DEFAULT_IDLE_TIMEOUT",
    "DEFAULT_MAX_CLIENTS",
    "DEFAULT_MAX_OUTBOUND_EVENTS",
    "DEFAULT_MESSAGE_TIMEOUT",
    "FORBIDDEN_PARAM_KEYS",
    "HISTORY_STATUSES",
    "KNOWN_METHODS",
    "MAX_LINE_BYTES",
    "PROTOCOL_MINOR",
    "PROTOCOL_VERSION",
    "encode_message",
    "error_response",
    "error_to_dict",
    "event_envelope",
    "extract_request_id",
    "ok_response",
    "parse_line",
    "validate_params",
    "validate_request",
]
