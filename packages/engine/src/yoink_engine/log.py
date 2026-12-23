"""Structured, rotating, redacted logging for Yoink TUI, CLI, and daemon.

Logs live under the shared data directory (``<data>/logs/yoink.log``) and
rotate with the configured size/backup limits.  The redaction contract is
documented in ``docs/contracts/diagnostics.md``: cookie contents and paths'
contents, proxy credentials, auth headers, bearer tokens, secret-looking URL
query/fragment values, and raw environment secrets are never written to logs
or support bundles.
"""

from __future__ import annotations

import contextlib
import logging
import logging.handlers
import os
import re
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from yoink_engine.config import AppConfig, data_dir, state_dir

REDACTED = "[redacted]"

# URL with userinfo/query/fragment.  We keep scheme+host+path but remove any
# credentials and replace query/fragment values (tokens often hide there).
_URL_RE = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)(?P<rest>[^\s'\"<>]+)")
_USERINFO_RE = re.compile(r"(?P<user>[^/@\s:]+)(?::(?P<password>[^/@\s]*))?@")
_AUTH_HEADER_RE = re.compile(
    r"(?i)\b(?P<name>authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-auth-token)"
    r"\s*[:=]\s*(?P<value>[^\r\n]+)"
)
_BEARER_RE = re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{4,}")
_KV_SECRET_RE = re.compile(
    r"(?i)(?P<keyquote>[\"']?)\b(?P<key>password|passwd|secret|token|api[_-]?key|access[_-]?token"
    r"|refresh[_-]?token|auth[_-]?token|cookie|proxy)\b(?P=keyquote)"
    r"(?P<sep>\s*[:=]\s*)(?P<value>'[^']*'|\"[^\"]*\"|[^\s,;&}]+)"
)
_FLAG_SECRET_RE = re.compile(
    r"(?i)(?P<flag>--cookies(?:-from-browser)?|--proxy|--password|--pass|--token)"
    r"(?P<sep>\s+|=)(?P<value>'[^']*'|\"[^\"]*\"|\S+)"
)
_PEM_RE = re.compile(
    r"-----BEGIN [A-Z ]+-----.*?-----END [A-Z ]+-----",
    re.DOTALL,
)
_ENV_SECRET_NAME = re.compile(
    r"(?i)(?:^|_)(?:token|secret|password|passwd|api_?key|auth|credential|cookie|proxy|webhook)s?(?:$|_)"
)


def redact_url(url: str) -> str:
    """Keep scheme/host/path and redact userinfo, query, and fragment."""
    if not url:
        return url
    match = _URL_RE.fullmatch(url.strip())
    if not match:
        return redact_text(url)
    scheme = match.group("scheme")
    rest = match.group("rest")
    rest = _USERINFO_RE.sub(f"{REDACTED}@", rest, count=1)
    # Split query/fragment only on the first '?' or '#'.
    cut = len(rest)
    for marker in ("?", "#"):
        index = rest.find(marker)
        if index != -1:
            cut = min(cut, index)
    base = rest[:cut]
    suffix = rest[cut:]
    if suffix:
        base += f"?{REDACTED}"
    return scheme + base


def _redact_url_match(match: re.Match[str]) -> str:
    scheme = match.group("scheme")
    rest = match.group("rest")
    # Do not swallow trailing punctuation that is likely sentence punctuation.
    trailing = ""
    while rest and rest[-1] in ").,;]}":
        # The redaction marker itself ends with ``]``; keep it intact so a
        # second redaction pass stays idempotent.
        if rest.endswith(REDACTED):
            break
        trailing = rest[-1] + trailing
        rest = rest[:-1]
    rest = _USERINFO_RE.sub(f"{REDACTED}@", rest, count=1)
    cut = len(rest)
    for marker in ("?", "#"):
        index = rest.find(marker)
        if index != -1:
            cut = min(cut, index)
    base = rest[:cut]
    if cut < len(rest):
        base += f"?{REDACTED}"
    return scheme + base + trailing


def redact_text(text: str) -> str:
    """Redact credentials, tokens, cookie values, and secret URL parts."""
    if not text:
        return text
    result = _PEM_RE.sub(REDACTED, text)
    result = _URL_RE.sub(_redact_url_match, result)
    result = _AUTH_HEADER_RE.sub(lambda m: f"{m.group('name')}: {REDACTED}", result)
    result = _BEARER_RE.sub(REDACTED, result)
    result = _FLAG_SECRET_RE.sub(lambda m: f"{m.group('flag')}{m.group('sep')}{REDACTED}", result)
    result = _KV_SECRET_RE.sub(
        lambda m: (
            f"{m.group('keyquote')}{m.group('key')}{m.group('keyquote')}{m.group('sep')}{REDACTED}"
        ),
        result,
    )
    return result


def redact_data(value: Any) -> Any:
    """Recursively redact strings in JSON-like structures."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if (
                _ENV_SECRET_NAME.search(key_str)
                and item is not None
                and item != ""
                and item != []
                and item != {}
            ):
                cleaned[key_str] = REDACTED
            else:
                cleaned[key_str] = redact_data(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact_data(item) for item in value]
    return value


def redact_mapping(mapping: Mapping[str, str]) -> dict[str, str]:
    """Redact secret-looking environment variable values."""
    cleaned: dict[str, str] = {}
    for key, value in mapping.items():
        cleaned[key] = REDACTED if _ENV_SECRET_NAME.search(key) else redact_text(value)
    return cleaned


class RedactingFormatter(logging.Formatter):
    """Formatter that applies the redaction contract to every record."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


_HANDLER_TAG = "_yoink_handler"


def log_dir(root: Path | None = None) -> Path:
    return (root or data_dir()) / "logs"


def log_file_path(root: Path | None = None) -> Path:
    return log_dir(root) / "yoink.log"


def _level_from(config: AppConfig | None, verbose: bool, level: str | None) -> int:
    if os.environ.get("DEBUG", "").strip().lower() == "yoink":
        return logging.DEBUG
    name = (level or (config.log_level if config is not None else "INFO")).upper()
    if verbose:
        name = "DEBUG"
    return getattr(logging, name, logging.INFO)


def setup_logging(
    config: AppConfig | None = None,
    *,
    level: str | None = None,
    verbose: bool = False,
    console: bool = False,
    enabled: bool | None = None,
    log_root: Path | None = None,
    stream: Any | None = None,
) -> logging.Logger:
    """Configure the ``yoink`` logger tree with rotating redacted file logs.

    Calling this repeatedly (common in tests and embedded clients) replaces
    only handlers installed by this function.  A read-only data directory
    degrades gracefully to console/no file logging instead of crashing.
    """
    logger = logging.getLogger("yoink")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_TAG, False):
            logger.removeHandler(handler)
            with contextlib.suppress(Exception):
                handler.close()

    numeric = _level_from(config, verbose, level)
    formatter = RedactingFormatter(
        "%(asctime)s %(levelname)s %(name)s [pid=%(process)d] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )

    file_enabled = True if config is None else bool(getattr(config, "log_enabled", True))
    if enabled is not None:
        file_enabled = bool(enabled)
    if file_enabled:
        try:
            target = log_file_path(log_root)
            target.parent.mkdir(parents=True, exist_ok=True)
            max_bytes = config.log_max_bytes if config is not None else 1_000_000
            backups = config.log_backup_count if config is not None else 3
            handler = logging.handlers.RotatingFileHandler(
                target,
                maxBytes=max_bytes,
                backupCount=backups,
                encoding="utf-8",
            )
            handler.setLevel(numeric)
            handler.setFormatter(formatter)
            setattr(handler, _HANDLER_TAG, True)
            logger.addHandler(handler)
        except OSError:
            pass

    if console or verbose:
        console_handler = logging.StreamHandler(stream or sys.stderr)
        console_handler.setLevel(numeric)
        console_handler.setFormatter(formatter)
        setattr(console_handler, _HANDLER_TAG, True)
        logger.addHandler(console_handler)

    if not any(getattr(handler, _HANDLER_TAG, False) for handler in logger.handlers):
        null_handler = logging.NullHandler()
        setattr(null_handler, _HANDLER_TAG, True)
        logger.addHandler(null_handler)
    return logger


def get_logger(name: str = "yoink") -> logging.Logger:
    if name == "yoink" or name.startswith("yoink."):
        return logging.getLogger(name)
    return logging.getLogger(f"yoink.{name}")


def last_error_path() -> Path:
    return state_dir() / "last_error.txt"


def record_last_error(message: str, *, context: str = "") -> None:
    """Persist a redacted last-error summary for doctor/support bundles."""
    path = last_error_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        body = f"{stamp}\n"
        if context:
            body += f"context: {redact_text(context)}\n"
        body += redact_text(message) + "\n"
        path.write_text(body, encoding="utf-8")
    except OSError:
        pass


def read_last_error() -> str:
    try:
        return redact_text(last_error_path().read_text(encoding="utf-8").strip())
    except OSError:
        return ""


__all__ = [
    "REDACTED",
    "RedactingFormatter",
    "get_logger",
    "last_error_path",
    "log_dir",
    "log_file_path",
    "read_last_error",
    "record_last_error",
    "redact_data",
    "redact_mapping",
    "redact_text",
    "redact_url",
    "setup_logging",
]
