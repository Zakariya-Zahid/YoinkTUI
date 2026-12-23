# Completion Hooks (v1.1)

> Status: ✅ accepted (v1.1) · Reference implementation:
> `packages/engine/src/yoink_engine/hooks.py`,
> `packages/engine/src/yoink_engine/service.py`,
> `packages/engine/src/yoink_engine/config.py`
>
> Hooks are an opt-in engine feature. They run only for engine-owned items
> (engine CLI, daemon, Python SDK, and future clients). The legacy v1 TUI path
> keeps its existing behavior in v1.1 and adopts engine hooks in v1.2.

## 1. Configuration

Hooks are disabled by default and configured in `[hooks]`:

```toml
[hooks]
# Argv-style templates, run WITHOUT a shell. Each list entry is one command.
commands = [
  "notify-send \"Yoink\" \"{title} {status}\"",
  "python3 /home/me/bin/yoink-hook.py",
]
# Optional HTTP(S) POST of a JSON event payload. Empty disables the webhook.
webhook_url = ""
# Per-attempt timeout in seconds (0 < timeout <= 120; default 10).
timeout = 10.0
# Extra attempts after a failure (0..5; default 0).
retries = 0
```

Validation and env overrides:

- Invalid values warn and fall back to defaults:
  - `timeout` outside `(0, 120]` -> `10.0`;
  - `retries` outside `0..5` -> `0`;
  - `webhook_url` not starting with `http://` or `https://` -> disabled.
- `commands` must be a list of strings; entries that fail to parse or contain
  unknown placeholders are reported as failed hooks at run time and do not
  affect downloads.
- Environment overrides: `YOINK_HOOK_WEBHOOK_URL`, `YOINK_HOOK_TIMEOUT`,
  `YOINK_HOOK_RETRIES` (the legacy `YOINKTUI_*` aliases do not add hook keys).
  Command lists are config-file only in v1.1.
- Secrets in hook config are redacted in logs and support bundles; the webhook
  URL is replaced with `[redacted]` in bundle exports. Legacy
  `--print-config` remains the effective config output for v1 compatibility,
  so protect your config file and do not commit webhook tokens.

## 2. Command templates

Each entry is split with `shlex.split` (POSIX rules on Linux/macOS) **before**
placeholder substitution. That keeps a title with spaces, quotes, or newlines
inside a single argument. Windows uses non-POSIX quoting rules with matching
quote stripping. Commands never run through a shell.

Supported placeholders (strict - unknown placeholders fail the hook):

| Placeholder | Value |
|-------------|-------|
| `{event}` | `done` \| `failed` \| `cancelled` |
| `{id}` | queue item id |
| `{url}` | source URL |
| `{title}` | media title (may be empty) |
| `{path}` | output path (`done`) or empty |
| `{error}` | error message (`failed`) or empty |
| `{reason}` | typed error reason or `interrupted` |
| `{status}` | item status (`done`/`failed`/`cancelled`/`interrupted`) |
| `{uploader}` | uploader/channel if known |

> Quote templates carefully: because splitting happens before substitution,
> `notify-send {title}` passes a multi-word title as multiple arguments. Write
> `notify-send "{title}"` to keep it as one argument. Placeholder values are
> not shell-escaped and never interpreted by a shell.

The same values are exported to the command environment:

| Variable | Value |
|----------|-------|
| `YOINK_HOOK_EVENT` | event name |
| `YOINK_ITEM_ID` | queue item id |
| `YOINK_ITEM_URL` | source URL |
| `YOINK_ITEM_TITLE` | media title |
| `YOINK_ITEM_PATH` | output path |
| `YOINK_ITEM_ERROR` | error message |
| `YOINK_ITEM_REASON` | typed error reason |
| `YOINK_ITEM_STATUS` | item status |
| `YOINK_ITEM_UPLOADER` | uploader/channel |

The child inherits the engine process environment. Commands are executed with
UTF-8 decoding, captured stdout/stderr (bounded for log messages), and the
configured timeout. Non-zero exit, timeout, missing executable, malformed
quoting, and unknown placeholders are logged (redacted) and counted as failed
hook attempts; retries happen synchronously within the hook runner thread.

## 3. Webhook payload

When `webhook_url` is set, the engine sends one HTTP POST per event with
`Content-Type: application/json` and `User-Agent: yoink-engine`:

```json
{
  "event": "done",
  "item": {
    "id": "a1b2c3d4e5f6",
    "url": "https://example.com/watch?v=abc",
    "title": "Example",
    "uploader": "Example Channel",
    "status": "done",
    "output_path": "/home/me/Videos/yoinktui/Example.mkv",
    "error": "",
    "reason": ""
  },
  "timestamp": 1765000000.0
}
```

Only 2xx responses count as success. Non-2xx status, network errors, timeouts,
and invalid URLs fail the webhook attempt and are logged redacted; retries use
the same `timeout`/`retries` policy. The webhook runs asynchronously like
command hooks and never blocks the queue worker.

## 4. Events, ordering, and failure isolation

- Events are `done`, `failed` (including `interrupted` after shutdown), and
  `cancelled`. Item state, queue persistence, and the history record are saved
  **before** hooks are scheduled.
- Hook execution is asynchronous (daemon thread per event). A failing, missing,
  or slow hook **never** changes item status, history, or exit status and never
  blocks remaining queue items.
- Items removed via `item.remove` are not sent to hooks.
- Every hook log line and error summary passes through the engine redaction
  contract (`docs/contracts/diagnostics.md`).
- A failing hook is best-effort: there is no dead-letter queue or retry after
  the configured attempts.

## 5. Examples

Linux desktop notification:

```toml
[hooks]
commands = [
  "notify-send -a Yoink \"Yoink: {status}\" \"{title} — {path}\"",
]
```

macOS notification via `osascript`:

```toml
[hooks]
commands = [
  "osascript -e 'display notification \"{title}\" with title \"Yoink\"'",
]
```

Custom script receiving structured env vars:

```toml
[hooks]
commands = ["/usr/local/bin/yoink-done.sh"]
```

```bash
#!/bin/sh
# YOINK_HOOK_EVENT, YOINK_ITEM_ID, YOINK_ITEM_URL, YOINK_ITEM_TITLE,
# YOINK_ITEM_PATH, YOINK_ITEM_ERROR, YOINK_ITEM_REASON, YOINK_ITEM_STATUS,
# and YOINK_ITEM_UPLOADER are set.
[ "$YOINK_HOOK_EVENT" = "done" ] || exit 0
printf '%s\t%s\n' "$YOINK_ITEM_STATUS" "$YOINK_ITEM_TITLE" >> "$HOME/yoink-done.log"
```

Webhook only:

```toml
[hooks]
webhook_url = "https://hooks.example/yoink"
timeout = 5.0
retries = 2
```

Hooks are local trusted configuration only: the RPC surface cannot create,
change, or trigger arbitrary commands, and the **engine process** (daemon or
embedded CLI) owns hook execution.
