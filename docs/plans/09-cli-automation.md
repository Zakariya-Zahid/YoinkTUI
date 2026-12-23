# Module 09 — CLI & Automation

> Status: 🟢 v1.0 complete (M1–M3); v1.1 engine CLI + hooks implemented ·
> Phase: 3/6 · Primary files: `src/yoinktui/__main__.py`,
> `src/yoinktui/cli.py` (legacy terminal CLI),
> `packages/engine/src/yoink_engine/cli.py`, `hooks.py`
>
> v1.1 provides completion hooks and the engine CLI/daemon client surface
> (`yoink`); legacy `yoinktui` stays supported and behavior-unchanged. v1.2
> moves clipboard watch and shell completions into scope.

## 1. Purpose

Own **headless use and integration**: command-line flags, non-interactive
downloading, config management, and hooks that let other tools drive us.

## 2. Current state

- Headless downloading via `yoinktui <URL>` without launching the TUI.
- Full flag surface: `-o/--output-dir`, `-f/--format`, `-m/--mode`, `--preset`,
  `--output-template`, quality/container/audio flags, post-processing options.
- Automation features: `-q/--quiet`, `--json` NDJSON stream, `--dry-run`,
  `--print-command`, `--batch-file` / stdin (`-`), `--yes-playlist`,
  `--playlist-items`.
- Structured, stable exit codes mapped from backend `ErrorReason`.
- v1.1 engine CLI (`yoink`, plus `yoinkd` alias for `yoink serve`) implements
  local-daemon/engine client commands: `serve`, `status`, `probe`, `download`,
  `queue list|get|add|probe|pause|resume|cancel|retry|remove`,
  `history list|show|stats`, top-level item-control aliases, `doctor`,
  `support-bundle`, `--print-config`, `--write-default-config`, `--json`,
  `--quiet`, `--verbose`, `--no-log`, plus `yoink <URL>`/stdin shorthand.
  Explicit `--socket` is attach-only; one-shot `download` attaches to a running
  daemon or embeds `EngineService` for that invocation. Legacy one-shot
  `yoinktui` downloads stay supported and unchanged.
- v1.1 completion hooks in `yoink_engine/hooks.py` run argv-template commands
  (no shell) and/or POST a JSON webhook after engine item state/history are
  saved; placeholders/env metadata, timeout, retries, failure isolation, and
  redaction are documented in [`docs/contracts/hooks.md`](../contracts/hooks.md).
  Hooks are disabled by default and only engine-owned items fire them in v1.1.
- Clipboard watch and shell completions are planned for v1.2 (WS 09.5–09.6).

## 3. Goals

- `yoinktui <url>` works without interacting with the TUI.
- Flags mirror config (module 07) with highest precedence.
- A stable, documented interface for scripts and other TUIs/tools.
- v1.1: `yoink` engine CLI/client commands for the local daemon/engine and
  safe, opt-in completion hooks.
- v1.2: clipboard watch and shell completions for the engine/TUI CLIs.

**Non-goals:** a public network server or remote access. The local daemon is
defined in module 13 and is local-IPC-only in v1.1. Legacy `yoinktui` CLI flags
and behavior are not broken in v1.1.

## 4. Workstreams

### WS 09.1 — Argument surface — **[P1]**
- [x] `yoinktui [URL]` — TUI when no URL, direct download when given.
- [x] Flags: `-o/--output-dir`, `-f/--format`, `-m/--mode`,
      `--quality-cap`, `--container`, `--audio-format`, `--proxy`,
      `--cookies-from-browser`, `-q/--quiet`, `--json`, `--dry-run`.
- [x] Global: `--config PATH`, `--print-config`, `--write-default-config`,
      `--version`, `--doctor`.
- [x] Precedence: flags > env > config file > defaults (tested).

### WS 09.2 — Non-interactive mode — **[P1]**
- [x] Plain/quiet progress to stdout; `--json` NDJSON event stream.
- [x] Meaningful exit codes per error class (module 01 taxonomy).
- [x] `--yes-playlist` / `--playlist-items` passthrough.
- [x] Batch mode: read URLs from stdin / a file.

### WS 09.3 — yt-dlp passthrough & escape hatch — **[P2]**
- [x] `--ytdlp-arg=…` (repeatable) forwarded verbatim.
- [x] `--print-command` to show the exact invocation (shared with 05.4).
- [x] Pass-through for advanced users without polluting the config schema.

### WS 09.4 — Integration hooks (v1.1) — **[P0]**
- [x] Run configured completion/failure hooks from `EngineService` after the
      item state and history record are saved, so engine clients (CLI, daemon,
      SDK, future TUI/GUI) fire them consistently. TUI v1 adopts engine hooks in
      v1.2; until then the legacy path is unchanged.
- [x] Support argv-template command hooks (`notify-send`, custom scripts) and a
      webhook URL posting a JSON event; pass item metadata via environment
      variables and strict placeholders (`event`, `id`, `url`, `title`, `path`,
      `error`, `reason`, `status`, `uploader`).
- [x] Enforce configurable timeout/retries, isolate hook failures from download
      success, never block the queue worker (daemon thread per event), and
      redact secrets from logs and error summaries.
- [x] Add tests for success/failure/timeout/missing-command/quoting/retry/
      webhook/redaction behavior and document examples for desktop
      notifications and webhooks in [`docs/contracts/hooks.md`](../contracts/hooks.md).
- [x] Keep all hooks disabled by default and opt-in via config (module 07).

### WS 09.5 — Clipboard watch (v1.2) — **[P0]**
- [ ] Add opt-in clipboard watching (`--watch-clipboard` / config setting) with
      a cross-platform clipboard adapter and injectable fake for tests.
- [ ] Detect newly copied media URLs, validate/dedupe them, and present them to
      the user for confirmation before enqueueing/downloading.
- [ ] Ignore non-URLs, avoid clipboard history persistence/logging, and pause or
      rate-limit polling while the app is busy/idle as needed.
- [ ] Provide graceful degradation when no clipboard backend is available and
      document privacy behavior.

### WS 09.6 — Shell completions (v1.2) — **[P0]**
- [ ] Generate bash, zsh, and fish completions from the parser surface(s) so
      flags and subcommands cannot drift (engine CLI `yoink`; legacy `yoinktui`
      where applicable).
- [ ] Expose a stable command (`yoink --completions bash|zsh|fish`, and
      `yoinktui` if retained) and document installation; keep stdout clean for
      scripting.
- [ ] Add smoke/snapshot tests for generated scripts and flag coverage.

### WS 09.7 — Engine/daemon client CLI (v1.1) — **[P0]**
- [x] Add typed engine client commands under `yoink` for status/probe/queue
      operations (`list`, `get`, `add`, `probe`, `pause`, `resume`, `cancel`,
      `retry`, `remove`, plus top-level control aliases) and history queries
      (`list`, `show`, `stats`), using the module 13 local protocol or
      in-process client; `yoink download`/`yoink <URL>` provides one-shot
      engine downloads.
- [x] Provide clear errors/exit codes when the daemon is not running, the socket
      is unavailable, or the protocol version mismatches (`daemon_unavailable`
      = 3, `handshake_required`/`unsupported_version` = 4, plus typed download
      exit codes 10–17/130).
- [x] Support human-readable and JSON (`--json`) output plus `--quiet` for
      automation without changing the legacy one-shot `yoinktui URL` contract.
- [x] Document daemon startup with `yoink serve`/`yoinkd`, systemd/launchd/
      Task Scheduler examples, and script/client examples in README and
      [`docs/contracts/local-protocol.md`](../contracts/local-protocol.md).
- [x] Keep legacy `yoinktui` CLI flags/behavior working unchanged in v1.1.

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M1 — Basic CLI | WS 09.1 | `yoinktui URL -o DIR -f 137` downloads headlessly |
| M2 — Automatable | WS 09.2 | `--json` + exit codes + batch/stdin |
| M3 — Integrable | WS 09.3 | Passthrough + `--print-command` (v1.0) |
| M4 — Engine CLI & hooks (v1.1) | WS 09.4, 09.7 | Completion hooks + `yoink` engine/daemon client CLI; legacy `yoinktui` unchanged |
| M5 — Client polish (v1.2) | WS 09.5–09.6 | Opt-in clipboard watch + shell completions |

## 6. Acceptance criteria

- Engine CLI (`yoink`), daemon, and SDK use one engine path; legacy `yoinktui`
  behavior stays unchanged in v1.1 (TUI parity returns in v1.2).
- `--dry-run --print-command` prints the command and downloads nothing.
- Exit codes are stable and documented.
- `--json` output is valid NDJSON parseable line-by-line.
- Hooks never change a download's success state or block the queue when they
  fail/time out; clipboard watch is opt-in and requires confirmation (v1.2).
- Completions cover the documented CLI surface (v1.2), and engine/daemon client
  commands work against `yoink serve` with clear errors when it is unavailable.

## 7. Dependencies

- Module 01 (engine + taxonomy), 07 (config precedence), 05 (queue for batch),
  12 (logging), 13 (engine service + local protocol).

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| CLI/TUI drift | Engine CLI/daemon/SDK call one engine + one config resolver; TUI v1 behavior-frozen and migrates in v1.2 |
| Flag explosion | Curated flags + `--ytdlp-arg` escape hatch |
| TUI-vs-headless UX | Explicit `--json`/`--quiet` contracts |
| Hook command injection/secrets | User-owned config only; no untrusted RPC args; timeouts; redaction |
| Clipboard privacy/surprise downloads | Opt-in, confirm before enqueue, no clipboard history/logging |
| Completions drift from CLI | Generate from parser + coverage test |

## 9. Metrics

- % of downloads via CLI vs TUI (informational).
- CLI integration test coverage.

## 10. Open questions

- Is `yoinktui URL` expected to open the TUI pre-filled or to download?
  (Resolved in v1.0: download; `--tui` forces the UI.)
- Do we need a long-running queue server, or is per-invocation enough?
  (Resolved: local-only `yoink serve` in v1.1; no public network server.)
- ~~Should `yoink <URL>` perform one-shot engine downloads in v1.1, or only
  daemon/queue/history commands while `yoinktui <URL>` handles legacy one-shot?~~
  Resolved (v1.1): both `yoink <URL>` and `yoink download <URL>` attach to a
  running daemon at the default endpoint or embed `EngineService` for the
  invocation; explicit `--socket` is attach-only, and legacy `yoinktui URL`
  stays unchanged.
- Which clipboard backend/dependency should power clipboard watch (v1.2), and
  should it be a core dependency or optional extra?
