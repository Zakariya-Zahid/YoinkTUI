# Diagnostics, Logging & Support Bundles (v1.1)

> Status: ✅ accepted (v1.1) · Reference implementation:
> `packages/engine/src/yoink_engine/log.py`,
> `packages/engine/src/yoink_engine/diagnostics.py`
>
> Applies to the engine CLI/daemon (`yoink`), Python SDK/embedded service, and
> the legacy `yoinktui` CLI/TUI diagnostics flags. Diagnostics are local-only;
> creating a support bundle never requires network access.

## 1. Logging

### Locations

- Log directory: `<data>/logs/` where `<data>` is the shared v1 data directory
  (`$XDG_DATA_HOME/yoinktui`, default `~/.local/share/yoinktui`) on all
  platforms in v1.1.
- Active log file: `<data>/logs/yoink.log`.
- Rotated files: `yoink.log.1`, `yoink.log.2`, ... up to
  `[logging].backup_count` (default 3).
- Last-error summary: `<state>/last_error.txt` where `<state>` is
  `$XDG_STATE_HOME/yoinktui` (default `~/.local/state/yoinktui`).

Logs are local files with best-effort user-only creation under the user's data
directory. Logging failures (for example a read-only data directory) degrade
gracefully and never crash a download, the TUI, or the daemon.

### Configuration and precedence

```toml
[logging]
level = "INFO"          # DEBUG | INFO | WARNING | ERROR | CRITICAL
enabled = true          # false disables file logging for all clients
max_bytes = 1000000     # >= 1024; rotation threshold per file
backup_count = 3        # 0..20 rotated files retained
```

- File settings are shared by the engine CLI, daemon, SDK/embedded service, and
  legacy `yoinktui` diagnostics.
- Environment overrides: `YOINK_LOG_LEVEL`, `YOINKTUI_LOG_LEVEL`,
  `YOINK_LOG_ENABLED`, `YOINKTUI_LOG_ENABLED` (`YOINK_*` wins if both are set),
  plus `DEBUG=yoink` which forces DEBUG verbosity.
- `--verbose` raises console and file verbosity to DEBUG. On the engine CLI and
  legacy `yoinktui`, `--verbose` also mirrors logs to stderr; normal command
  stdout is not polluted.
- `--no-log` disables file logging for that single invocation without editing
  config. It does not disable explicit `--verbose` console logging.
- `yoink serve --log-level LEVEL` overrides `[logging].level` for the daemon.
- Defaults are rotating logs enabled at `INFO`, 1,000,000 bytes per file, 3
  backups.

### Format

```
2026-12-16T12:34:56+0000 INFO yoink.engine [pid=1234] engine started (workers=1, ...)
```

Every formatted record passes through `RedactingFormatter` before writing.

## 2. Redaction contract

Redaction is applied **before** bytes are written to any log handler and
**before** any value is added to a support bundle. The following are never
present in logs or bundles:

- **Cookies:** cookie file paths are removed from exported config; cookie
  contents are never read or logged. `--cookies ...`,
  `--cookies-from-browser ...`, and `cookie:`/`set-cookie:` header values are
  redacted.
- **Proxy credentials:** `--proxy`, `proxy=...`, and URL userinfo
  (`scheme://user:pass@host`) are redacted. Proxy and webhook config values are
  fully replaced with `[redacted]` in support bundles.
- **Auth headers and tokens:** `Authorization`, `Proxy-Authorization`,
  `X-API-Key`, `X-Auth-Token`, `Bearer`/`Basic` credentials, and key/value
  matches for `password`, `secret`, `token`, `api_key`, access/refresh/auth
  tokens are replaced with `[redacted]`.
- **URL secrets:** URL query strings and fragments are replaced with
  `?[redacted]`; userinfo is replaced with `[redacted]@`. Scheme, host, and
  path are retained for debugging.
- **Secrets in yt-dlp flags:** values for `--cookies`, `--cookies-from-browser`,
  `--proxy`, `--password`, `--pass`, and `--token` (space or `=` separated) are
  replaced with `[redacted]`.
- **PEM blocks:** any `-----BEGIN ...-----` to `-----END ...-----` block is
  replaced with `[redacted]`.
- **Environment:** the support bundle exports only an allowlist of environment
  variables (`HOME`, `USERPROFILE`, `TERM`, `COLORTERM`, `TERM_PROGRAM`,
  `SHELL`, `LANG`, `LC_ALL`, `DEBUG`, and `YOINK_*`/`YOINKTUI_*`/`XDG_*`
  variables). Names that look secret (`token`, `secret`, `password`, `auth`,
  `credential`, `cookie`, `api_key`, `proxy`, `webhook`) are wholly replaced
  with `[redacted]`; all other values still pass through text redaction.

Redaction is best-effort pattern/key-based defense in depth; do not put secrets
in titles, custom hook command arguments, or file names you expect to keep
private. Hooks are local trusted configuration.

## 3. Doctor (`--doctor`)

`yoink --doctor` (and `yoink doctor`) collects and prints a JSON-friendly
diagnostic report; `yoink --json --doctor` prints the report as one JSON object.
Legacy `yoinktui --doctor` keeps its existing lines and appends the expanded
v1.1 details. Fields include:

- engine version, protocol version/minor;
- platform system/release/version/machine, Python version/implementation and
  executable path;
- yt-dlp and ffmpeg paths, versions, and actionable detail/age warnings;
- config file path and whether it exists;
- data/state/log/last-error/socket paths and the support-bundle command hint;
- effective logging settings;
- download directory path and a write probe result;
- cookie source presence only (`file` or `browser`, never the path/content);
- redacted config warnings;
- daemon status at the configured socket/pipe (running state, status payload,
  or connection detail) — probed locally without auto-spawning;
- terminal capability hints (`TERM`, `COLORTERM`, `TERM_PROGRAM`, TTY flag);
- last recorded redacted error, if any.

`yoink --doctor` exits `0` when dependencies are available and the download
directory is writable; otherwise `1`. `yoinktui --doctor` keeps its legacy exit
rule (dependencies ok and download dir writable). Diagnostics failures never
crash the command.

## 4. Support bundle (`--support-bundle [PATH]`)

Both `yoink --support-bundle [PATH]` / `yoink support-bundle [PATH]` and
`yoinktui --support-bundle [PATH]` create a single `.tar.gz` with mode `0600`
and print its path to stdout. `yoink --json --support-bundle` prints
`{"path": "..."}`.

- **Default path:** `./yoink-support-YYYYMMDD-HHMMSS.tar.gz` in the current
  directory (UTC timestamp). If `PATH` is an existing directory or ends with a
  path separator, the default filename is created inside it; otherwise `PATH`
  is used as the output file.
- **No network access** is required; no downloads are started.
- **Contents** (all UTF-8 JSON/TOML/text unless noted):

| Member | Description |
|--------|-------------|
| `manifest.json` | Creation timestamp, engine/protocol versions, redaction marker, and list of all archive members |
| `doctor.txt` | Human-readable redacted doctor report |
| `doctor.json` | Structured doctor report (redacted recursively) |
| `config.redacted.toml` | Effective config TOML with secrets removed/redacted |
| `config.redacted.json` | Effective config JSON-friendly dict, redacted |
| `queue.summary.json` | Queue total/status counts and up to 200 item summaries (id, redacted URL/title/uploader, status, clip section, redacted error/path) |
| `history.summary.json` | History availability, stats, and up to 100 recent record summaries (redacted URL/title/uploader/path/error reason) |
| `environment.json` | Allowlisted, redacted environment subset |
| `last_error.txt` | Redacted last-error summary (may be empty) |
| `logs/yoink.log*` | Redacted copies of available rotated log files, bounded to ~4 MB total |

The support bundle is written atomically enough to remove a partial output file
on failure. It deliberately does not copy cookie files, credential stores,
browser profile data, the raw environment, or the raw config file.

## 5. Error logging and last error

- Fatal item failures are persisted (redacted) to `<state>/last_error.txt` with
  a timestamp, context, and message; probe failures update it too.
- Item status, history records, and queue state are updated before hooks run.
  Hook failure/timeout output is logged redacted and never changes download
  success state.
- Raw tool stderr is summarized/classified in logs and redacted through the same
  formatter; it is not exposed in support bundles outside redacted summaries.

## 6. Verification checklist

Automated tests cover:

- rotating file creation and bounded backups;
- `--verbose` console output and `--no-log` opt-out;
- `YOINK_*`/`YOINKTUI_*` logging config precedence;
- redaction of cookies paths/values, proxy credentials, auth headers, tokens,
  URL query/fragment secrets, PEM blocks, and secret environment keys;
- support bundle member presence, redaction of secrets planted in config,
  logs, queue/history titles/URLs, last error, and environment, plus file mode;
- doctor report fields and CLI/legacy CLI exit behavior.
