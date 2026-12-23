"""Completion hooks for engine-completed items.

Hooks are opt-in via ``[hooks]`` configuration.  Two kinds are supported:

* ``commands`` — argv-style command templates run without a shell.  Templates
  are split with :func:`shlex.split` *before* placeholder substitution so a
  title containing spaces or quotes stays one argument; placeholders are
  ``{event}``, ``{id}``, ``{url}``, ``{title}``, ``{path}``, ``{error}``,
  ``{reason}``, ``{status}`` and ``{uploader}``.  Item metadata is also passed
  through ``YOINK_HOOK_*`` / ``YOINK_ITEM_*`` environment variables.
* ``webhook_url`` — an HTTP(S) POST of a JSON event payload.

All hooks run in a background thread with a timeout and retry policy.  A
missing command, non-zero exit, timeout, or network error is logged (redacted)
and never changes the download's success state or blocks the queue worker.
"""

from __future__ import annotations

import json
import logging
import os
import shlex
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from yoink_engine.config import AppConfig
from yoink_engine.log import redact_text

_PLACEHOLDERS = (
    "event",
    "id",
    "url",
    "title",
    "path",
    "error",
    "reason",
    "status",
    "uploader",
)


@dataclass(frozen=True, slots=True)
class HookResult:
    kind: str
    target: str
    ok: bool
    error: str = ""


class _StrictContext(dict[str, str]):
    def __missing__(self, key: str) -> str:
        raise KeyError(key)


def _context(event: str, item: dict[str, Any]) -> dict[str, str]:
    status = str(item.get("status") or event)
    return _StrictContext(
        event=str(event),
        id=str(item.get("id") or ""),
        url=str(item.get("url") or ""),
        title=str(item.get("title") or ""),
        path=str(item.get("output_path") or item.get("path") or ""),
        error=str(item.get("error") or ""),
        reason=str(item.get("reason") or ""),
        status=status,
        uploader=str(item.get("uploader") or ""),
    )


def _hook_env(context: dict[str, str]) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "YOINK_HOOK_EVENT": context["event"],
            "YOINK_ITEM_ID": context["id"],
            "YOINK_ITEM_URL": context["url"],
            "YOINK_ITEM_TITLE": context["title"],
            "YOINK_ITEM_PATH": context["path"],
            "YOINK_ITEM_ERROR": context["error"],
            "YOINK_ITEM_REASON": context["reason"],
            "YOINK_ITEM_STATUS": context["status"],
            "YOINK_ITEM_UPLOADER": context["uploader"],
        }
    )
    return env


def expand_command(template: str, context: dict[str, str]) -> list[str]:
    """Split a command template without a shell and expand placeholders.

    Splitting happens first, so ``"{title} finished"`` remains one argument
    even when the title contains spaces, quotes, or newlines.  Raises
    ``ValueError`` for malformed quoting or unknown placeholders.
    """
    posix = os.name != "nt"
    try:
        tokens = shlex.split(template, posix=posix)
    except ValueError as exc:
        raise ValueError(f"invalid command template quoting: {exc}") from exc
    if not posix:
        tokens = [
            token[1:-1]
            if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'"
            else token
            for token in tokens
        ]
    expanded: list[str] = []
    for token in tokens:
        try:
            expanded.append(token.format_map(context))
        except (KeyError, ValueError) as exc:
            raise ValueError(f"invalid hook placeholder: {exc}") from exc
    return expanded


def _run_command(
    template: str,
    context: dict[str, str],
    *,
    timeout: float,
    logger: logging.Logger,
) -> HookResult:
    safe_template = redact_text(template)
    try:
        argv = expand_command(template, context)
    except ValueError as exc:
        message = redact_text(f"invalid hook command {safe_template!r}: {exc}")
        logger.warning(message)
        return HookResult("command", safe_template, False, message)
    if not argv:
        message = "hook command is empty"
        logger.warning(message)
        return HookResult("command", safe_template, False, message)
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_hook_env(context),
            check=False,
        )
    except subprocess.TimeoutExpired:
        message = redact_text(f"hook command timed out after {timeout:g}s: {safe_template}")
        logger.warning(message)
        return HookResult("command", safe_template, False, message)
    except OSError as exc:
        message = redact_text(f"hook command could not run ({exc}): {safe_template}")
        logger.warning(message)
        return HookResult("command", safe_template, False, message)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:500]
        message = f"hook command exited with {proc.returncode}: {safe_template}"
        if detail:
            message += f" ({redact_text(detail)})"
        message = redact_text(message)
        logger.warning(message)
        return HookResult("command", safe_template, False, message)
    logger.debug("hook command succeeded: %s", safe_template)
    return HookResult("command", safe_template, True)


def _webhook_payload(event: str, item: dict[str, Any]) -> dict[str, Any]:
    return {
        "event": event,
        "item": {
            "id": item.get("id", ""),
            "url": item.get("url", ""),
            "title": item.get("title", ""),
            "uploader": item.get("uploader", ""),
            "status": item.get("status", event),
            "output_path": item.get("output_path", ""),
            "error": item.get("error", ""),
            "reason": item.get("reason", ""),
        },
        "timestamp": time.time(),
    }


def _run_webhook(
    url: str,
    event: str,
    item: dict[str, Any],
    *,
    timeout: float,
    logger: logging.Logger,
) -> HookResult:
    body = json.dumps(_webhook_payload(event, item), ensure_ascii=False).encode("utf-8")
    try:
        request = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "User-Agent": "yoink-engine",
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            status = getattr(response, "status", 200)
        if not 200 <= int(status) < 300:
            message = f"webhook returned HTTP {status}: {redact_text(url)}"
            logger.warning(message)
            return HookResult("webhook", redact_text(url), False, message)
        logger.debug("webhook delivered to %s", redact_text(url))
        return HookResult("webhook", redact_text(url), True)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        message = f"webhook failed ({exc}): {redact_text(url)}"
        logger.warning(message)
        return HookResult("webhook", redact_text(url), False, message)


def run_hooks(
    config: AppConfig,
    event: str,
    item: dict[str, Any],
    *,
    logger: logging.Logger | None = None,
    retries: int | None = None,
) -> list[HookResult]:
    """Run all configured hooks synchronously (used by the service thread)."""
    log = logger or logging.getLogger("yoink.hooks")
    commands = list(config.hook_commands)
    webhook = config.hook_webhook_url.strip()
    if not commands and not webhook:
        return []
    context = _context(event, item)
    attempts = 1 if retries is None else 1 + max(0, retries)
    results: list[HookResult] = []
    for template in commands:
        last: HookResult | None = None
        for attempt in range(attempts):
            last = _run_command(
                template,
                context,
                timeout=config.hook_timeout,
                logger=log,
            )
            if last.ok:
                break
            if attempt + 1 < attempts:
                time.sleep(0.05 * (attempt + 1))
        if last is not None:
            results.append(last)
    if webhook:
        last = None
        for attempt in range(attempts):
            last = _run_webhook(
                webhook,
                event,
                item,
                timeout=config.hook_timeout,
                logger=log,
            )
            if last.ok:
                break
            if attempt + 1 < attempts:
                time.sleep(0.05 * (attempt + 1))
        if last is not None:
            results.append(last)
    return results


def schedule_hooks(
    config: AppConfig,
    event: str,
    item: dict[str, Any],
    *,
    logger: logging.Logger | None = None,
) -> threading.Thread | None:
    """Fire hooks in a daemon thread so queue workers never block."""
    if not config.hook_commands and not config.hook_webhook_url.strip():
        return None
    payload = dict(item)
    log = logger or logging.getLogger("yoink.hooks")

    def _worker() -> None:
        try:
            run_hooks(
                config,
                event,
                payload,
                logger=log,
                retries=config.hook_retries,
            )
        except Exception as exc:  # pragma: no cover - last-resort isolation
            log.warning(
                "hook runner crashed: %s",
                redact_text(f"{exc.__class__.__name__}: {exc}"),
            )

    thread = threading.Thread(target=_worker, name=f"yoink-hooks-{event}", daemon=True)
    thread.start()
    return thread


__all__ = [
    "HookResult",
    "expand_command",
    "run_hooks",
    "schedule_hooks",
]
