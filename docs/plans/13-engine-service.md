# Module 13 — Engine Service & Local API

> Status: 🟡 v1.1 release prepared — implementation + local gates and
> Linux/macOS/Windows CI green; version/docs updated and combined/engine-only
> wheels verified in clean envs; manual QA/tag/publish and v1.2 API
> stabilization pending · Phase: 5/6 · Primary files:
> `packages/engine/src/yoink_engine/service.py`, `protocol.py`, `ipc.py`,
> `daemon.py`, `client.py`, `cli.py`, `hooks.py`, `locks.py`;
> `packages/engine/pyproject.toml`;
> `docs/adr/0002-local-engine-multi-client.md`,
> `docs/adr/0003-engine-first-product-split.md`,
> `docs/contracts/local-protocol.md`, `docs/contracts/hooks.md`

## 1. Purpose

Own **Yoink Engine**: the standalone long-lived download engine and **local-only
API/SDK** that lets multiple clients drive it. The legacy TUI, engine CLI,
daemon, and future desktop GUI use the same queue, worker lifecycle, history
writes, cancellation, concurrency, and events. No client owns download
orchestration.

## 2. Current state

- **Standalone package:** `packages/engine/src/yoink_engine/` is the
  `yoink-engine` workspace package with no Textual dependency and no runtime
  third-party dependencies. Modules: `service.py`, `queue.py`, `library.py`,
  `config.py`, `presets.py`, `models.py`, `errors.py`, `ytdlp.py`, `process.py`,
  `protocol.py`, `ipc.py`, `daemon.py`, `client.py`, `hooks.py`, `log.py`,
  `diagnostics.py`, `locks.py`, `cli.py`.
- **Service ownership:** `EngineService` (`start`/`shutdown`, context manager)
  owns engine queue execution, worker pool, item status transitions, atomic
  queue persistence, SQLite history writes (`start`/`done`/`failed`/
  `cancelled`/`interrupted`), normalized events, per-item controls, bounded
  concurrency, and completion hooks. Restart/shutdown normalizes running items
  to `interrupted`; shutdown cancels process trees and releases state cleanly.
- **Protocol + transports:** versioned NDJSON v1.0 over Unix domain sockets
  (`$XDG_RUNTIME_DIR/yoink/engine.sock` fallback to state dir, mode 0600,
  Linux peer-UID check) and Windows named pipes (`\\.\pipe\yoink-<user>`);
  `hello` handshake with version/capabilities (`pause_resume`, platform,
  limits/features), strict parameter validation, forbidden raw yt-dlp/cookie/
  proxy/executable/output-path fields, `MAX_LINE_BYTES`, bounded per-client
  queues with progress coalescing, idle timeout, stale-socket cleanup, and
  lock-guarded single daemon. No TCP or public listener.
- **Daemon/CLI/SDK:** `yoink serve` is the canonical foreground daemon
  (`--config`, `--socket`, `--log-level`, `--idle-timeout`, SIGINT/SIGTERM
  clean shutdown); `yoinkd` is a real alias (`daemon_main`). `yoink` provides
  `status`, `probe`, `queue list|get|add|probe|pause|resume|cancel|retry|remove`,
  `history list|show|stats`, top-level item controls, `download`/`<URL>`
  one-shot (attach or embedded fallback; explicit `--socket` attach-only),
  `doctor`, `support-bundle`, `--json`/`--quiet`, and typed exit codes.
  `EmbeddedEngineClient` and `RemoteEngineClient` share one typed SDK surface
  with event listeners, wait helpers, reconnect/resync, and disconnect
  notifications.
- **Compatibility/coexistence:** `src/yoinktui/backend/*.py` are thin shims
  re-exporting `yoink_engine`; v1 config/queue/history paths remain unchanged;
  `StoreLock` (`<data>/engine.lock`, mode 0600) prevents the legacy TUI and an
  engine from writing shared stores concurrently. The legacy TUI/headless CLI
  keep their v1 execution paths in v1.1; full TUI migration is v1.2 (WS 03.6).
- **Implemented decisions/contracts:** ADR 0002, ADR 0003,
  `docs/contracts/local-protocol.md`, `docs/contracts/diagnostics.md`,
  `docs/contracts/hooks.md`; M0 decisions (hook shape, Windows pause
  capability, real `yoinkd`, unchanged v1 paths, `yoink <URL>` one-shot)
  are recorded in the local-protocol contract.
- **Verification:** engine suites (`tests/engine/`) cover protocol, IPC,
  daemon/client, service/queue/concurrency/recovery, hooks, diagnostics,
  engine CLI, compatibility/security, and Windows named-pipe helpers (skipped
  on POSIX); local total coverage 83.1%, engine 88%; full suite
  `477 passed, 3 skipped` on Linux. External Linux/macOS/Windows CI (including
  Windows named-pipe IPC, process control, and dual-wheel packaging) is green
  (run `51542029934`). Release preparation (versions/lock/changelog/docs,
  full local gate, combined + engine-only clean-env wheels, and Windows notes)
  is complete; manual cross-platform QA, `v1.1.0` tag, and publish remain.

## 3. Goals

- One service owns engine queue execution, item state, history records, events,
  cancellation, concurrency, and completion hooks.
- Standalone `yoink_engine` package with no Textual imports; usable embedded,
  as a local daemon, and as a future desktop sidecar.
- Engine CLI (`yoink`, daemon `yoink serve`/optional `yoinkd`) and Python client
  SDK covering every protocol command and event.
- Versioned, local-only NDJSON over Unix domain sockets (Linux/macOS) and named
  pipes (Windows); no public network listener and no raw yt-dlp arguments or
  arbitrary file paths through the RPC surface.
- Clear failure, shutdown, and restart behavior with no orphan processes;
  existing v1 TUI/CLI and v1 queue/history/config remain compatible.
- Clear ownership/coexistence rules while the legacy TUI remains separate until
  its v1.2 migration.

**Non-goals (v1.1):** mandatory TUI refactor/migration (v1.2), sidecar/bundled
executable packaging (v1.2), desktop GUI (v2.0), a web UI, a hosted/multi-user
service, a TCP/HTTPS listener, network authentication, remote access, or
exposing the daemon to a public port. Those require a separate product decision
and security design.

## 4. Workstreams

### WS 13.1 — Architecture & contracts — **[P0]**
- [x] Accept `docs/adr/0002-local-engine-multi-client.md` and
      `docs/adr/0003-engine-first-product-split.md`: engine-first product split,
      naming, monorepo package boundaries, no public server by default, TUI
      behavior-frozen in v1.1 and migrated in v1.2.
- [x] Define target package boundaries and entry points:
      `packages/engine` → `yoink_engine`, CLI `yoink`, daemon `yoink serve`
      (real `yoinkd` alias); legacy `yoinktui` stays a separately buildable root
      artifact (`src/yoinktui`) with compatibility shims in v1.1; later
      `packages/desktop`. Moving the TUI directory under `packages/tui` is not
      required for the v1.1 release.
- [x] Freeze ownership: `EngineService` owns engine queue, worker lifecycle,
      history writes, event fan-out, cancellation, concurrency, and hooks;
      `yoink_engine` stays free of Textual imports.
- [x] Define the shared client interface so embedded/in-process and IPC
      transports expose the same commands, results, events, errors, and
      capability/health queries (`yoink_engine.client.EngineClient`).
- [x] Document the protocol contract in `docs/contracts/local-protocol.md`:
      envelope, version negotiation, `hello`/capabilities, commands, events,
      error shape, limits, reconnect/resync rules, explicit startup/attach rules,
      and local security boundary.
- [x] Document data/config path compatibility for v1.1 (existing v1
      queue/history/config paths remain readable/writable) and single-writer /
      coexistence rules between legacy TUI v1 and the engine.
- [x] Add an import-boundary test proving `yoink_engine` has no Textual/TUI
      imports and that engine orchestration does not depend on screen/UI code.

### WS 13.2 — EngineService extraction — **[P0]**
- [x] Add `EngineService` in `yoink_engine` with explicit lifecycle (`start`,
      `shutdown`) and methods for enqueue, probe, query, pause, resume, cancel,
      retry, remove, and queue/history snapshots.
- [x] Extract shared queue/history/config/yt-dlp orchestration from
      `yoinktui/backend` into `yoink_engine`, leaving compatibility shims so the
      legacy TUI v1 (`yoinktui`) continues to work without visible changes.
- [x] Keep TUI v1 functional and behavior-frozen in v1.1; no early in-process
      adapter was landed, and full TUI screen migration is v1.2 (module 03
      WS 03.6).
- [x] Route engine CLI/daemon/SDK paths through the shared service/worker path
      while preserving legacy `yoinktui` CLI flags/behavior and the engine CLI's
      own `--json`/`--quiet`/`--dry-run`/exit-code contract.
- [x] Make the service own history lifecycle (`start`, `done`, `failed`,
      `cancelled`, `interrupted`) and atomic queue persistence with v1 data
      compatibility.
- [x] Implement per-item control (pause/resume/cancel/retry/remove) and
      continue-after-failure behavior consistently for engine clients.
- [x] Add bounded concurrency (`download.max_concurrent_downloads`, default 1,
      validated 1–16) with stable item ordering, per-item status, and clean
      shutdown.
- [x] Emit normalized events consumed by engine CLI JSON mode, daemon, SDK, and a
      future TUI adapter/GUI.
- [x] Preserve existing TUI flows and snapshots with no required v1.1 changes;
      add engine service/client parity tests and migration coverage for v1.0
      queues/history.

### WS 13.3 — Protocol & transports — **[P0]**
- [x] Use versioned NDJSON envelopes:
      requests `{"v": 1, "id": "...", "method": "...", "params": {...}}`,
      responses `{"v": 1, "id": "...", "ok": true|false, ...}`, and events
      `{"v": 1, "event": "...", "data": {...}}`.
- [x] Implement `hello` handshake returning protocol version, engine/server
      version, and capabilities (platform, pause/resume support, limits,
      features); reject unsupported major versions.
- [x] Commands: `hello`, `probe`, `snapshot`, `daemon.status`, `daemon.shutdown`,
      `queue.enqueue`, `queue.list`, `queue.get`, `history.list`, `history.get`,
      `history.stats`, `item.pause`, `item.resume`, `item.cancel`, `item.retry`,
      `item.remove`.
- [x] Events: `queued`, `started`, `progress`, `postprocess`, `done`, `failed`,
      `cancelled` (running-removal carries `removed: true`); include stable item
      id, URL/title, progress fields, and typed error reason/hint/action.
- [x] Unix socket path: `$XDG_RUNTIME_DIR/yoink/engine.sock`, falling back to
      `$XDG_STATE_HOME/yoink/engine.sock`; Windows named pipe:
      `\\.\pipe\yoink-<user>`; allow explicit `--socket`/config override.
- [x] Enforce user-only socket/pipe permissions, a single-instance lock, stale
      socket cleanup, connection/message timeouts, and a maximum line size
      (`MAX_LINE_BYTES = 1_048_576`).
- [x] Bound per-client event queues and coalesce high-frequency progress events
      so a slow client cannot stall downloads; support snapshot resync after a
      reconnect.
- [x] No TCP listener in v1.1; reject raw `--yt-dlp-arg`, arbitrary cookie
      paths, and output paths outside the engine's configured policy during
      protocol validation.

### WS 13.4 — Daemon, CLI, and client SDK — **[P0]**
- [x] Add `yoink serve` as the canonical foreground daemon command
      (`--config`, `--socket`, `--log-level`, `--idle-timeout`); provide the
      real `yoinkd` entry-point alias for background launchers. It loads config,
      owns an `EngineService`, handles SIGINT/SIGTERM, and shuts down cleanly.
- [x] Document explicit startup as the v1.1 default (`yoink serve` started by
      the user/automation); no implicit daemon auto-spawn from clients (one-shot
      `yoink download`/`yoink <URL>` embeds the engine only for that invocation
      when the default endpoint is unavailable). Document startup/socket
      discovery/logs and optional systemd user-unit/launchd/Task Scheduler
      examples.
- [x] Implement a public Python client SDK in `yoink_engine.client` with
      typed methods for every protocol command, event subscription, error
      taxonomy, capability/version queries, and both embedded/in-process
      (`EmbeddedEngineClient`) and `RemoteEngineClient` transports sharing one
      interface (including reconnect/resync).
- [x] Provide typed CLI client commands under `yoink` for queue/history/probe
      and one-shot operations consumed by module 09 WS 09.7; keep legacy
      one-shot `yoinktui URL` unchanged.
- [x] Ensure TUI v1 is not required to attach to the daemon in v1.1; prevent
      two independent engines/legacy TUI from writing the same queue/history
      concurrently via single-writer/lock rules (`StoreLock`). TUI in-process
      migration is v1.2 WS 03.6.
- [x] Make the engine SDK/daemon sidecar-ready: stable handshake/health/version
      metadata, clean process lifecycle, bounded shutdown, and no dependence on
      a terminal/UI; actual sidecar packaging is v1.2 WS 11.7.

### WS 13.5 — Security, recovery, and operations — **[P0]**
- [x] Write a local-IPC threat model and checklist in
      `docs/contracts/local-protocol.md` section 9: local-only transport, user
      permissions, peer credentials where supported, no network bind, no raw
      yt-dlp args, bounded requests/queues, validated output dirs, no arbitrary
      command execution, and secret redaction.
- [x] Make daemon/engine logs rotating and redacted; expose daemon/queue/protocol
      status through diagnostics (module 12: `status`, `doctor`, support bundle).
- [x] Ensure crash/restart recovery: stale socket cleanup, running items become
      `interrupted`, queue/history remain consistent, and shutdown kills child
      process trees.
- [x] Test malformed, oversized, and version-mismatched requests; slow clients;
      concurrent clients; SIGINT/SIGTERM; single-writer guard; and confirm no
      TCP port/listener is opened (`test_compat_security.py` import/source
      boundary checks).
- [x] Document that any future network/self-hosted mode needs a separate ADR,
      authentication, TLS via reverse proxy, quotas, sandboxing, and is never
      enabled by default (ADR 0002; local-protocol contract).

### WS 13.6 — Compatibility & evolution — **[P1]**
- [x] Expose a documented stable `yoink_engine` embedded Python API/SDK and
      client transport interface; keep v1 TUI/CLI compatibility shims for
      `yoinktui.backend` until v1.2 migration completes.
- [x] Define protocol compatibility: additive fields/minor changes are safe;
      unknown major versions are rejected; contract tests cover v1 and the
      capabilities handshake.
- [x] Keep v1.0/v1.1 queue/history/config data readable/writable; document the
      v1.2 path-migration policy (module 07 WS 07.6).
- [x] Add smoke tests using the same Python client a future GUI will use
      (embedded + daemon transports, snapshot/event resync).
- [~] Collect real TUI/CLI/sidecar client usage during v1.1/v1.2 and record
      API/protocol stabilization changes before the v2.0 desktop client locks
      against them (CLI/daemon usage covered; TUI migration and sidecar usage
      arrive in v1.2).

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M0 — Contracts | WS 13.1 | ADR 0002/0003, package layout, protocol contract, ownership, and compatibility/single-writer rules accepted |
| M1 — Service extraction | WS 13.2 | Standalone `yoink_engine` service works without Textual; engine clients use one orchestration path; legacy TUI v1 remains functional; parity/import tests pass |
| M2 — Daemon, CLI, SDK | WS 13.3–13.4 | `yoink serve`, `yoink` CLI, and Python client SDK execute every command/event on Linux/macOS/Windows |
| M3 — Secure & compatible | WS 13.5–13.6 | Security/recovery/limits tested; v1 data and TUI compatibility documented/tested; v1.2 sidecar readiness confirmed |

## 6. Acceptance criteria

- `yoink_engine` works from a plain Python process with no Textual import.
- Engine CLI, daemon, and Python SDK execute the same engine queue/history/event
  path; no UI client owns download orchestration in the engine package.
- TUI v1 remains functional and behavior-unchanged in v1.1; an optional early
  adapter does not alter UX or snapshots.
- `yoink serve` exposes only local IPC (Unix socket or Windows named pipe),
  with user-only permissions and no TCP listener; `yoink` CLI and client SDK
  cover all listed commands/events including pause/resume/cancel/retry/remove
  and queue/history queries.
- Malformed or oversized input never crashes the daemon; shutdown leaves no
  orphan yt-dlp/ffmpeg process; single-writer/coexistence rules prevent legacy
  TUI and engine corrupting shared stores.
- A v1.0 queue and history database continue to load after upgrade.
- Sidecar/desktop prerequisites are exposed (version/health/capabilities, clean
  lifecycle) so v1.2 packaging and v2.0 GUI need no engine redesign.

## 7. Dependencies

- Module 01 (process control), 03 (TUI compatibility/eventual migration), 05
  (queue model/semantics), 07 (config keys/paths), 08 (history store), 09 (CLI
  client surface/hooks), 10 (tests/CI), 12 (logging and diagnostics). Downstream:
  module 11 (sidecar/distribution) and module 14 (Desktop GUI).

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Package extraction/restructure churn | Compatibility shims for `yoinktui`; incremental extraction; preset TUI snapshots/legacy CLI tests |
| Legacy TUI and engine concurrent writers | Single-writer/coexistence lock; backup/migration tests; TUI joins engine in v1.2 |
| Stale socket or permissions bug | Lock + stale cleanup + 0600 socket/pipe tests per OS |
| Windows IPC/process differences | Named-pipe adapter + Windows CI + platform tests |
| Scope creep into a public server | ADR 0002/0003 non-goals; local IPC only in v1.1; no TCP; separate ADR for remote mode |
| Slow client stalls downloads | Bounded per-client queues, progress coalescing, timeouts |
| Layer leak into Textual/UI | Import-boundary test in CI |
| Two engines corrupt queue/history | Single-instance lock/ownership rule documented and tested |
| Sidecar needs undocumented engine behavior | Handshake/capabilities/health lifecycle implemented/tested in v1.1; packaging in v1.2 |

## 9. Metrics

- Download-orchestration implementations within `yoink_engine`: 1
  (`EngineService`); the legacy TUI duplicate path remains until v1.2 (tracked
  separately).
- Local RPC command round-trip latency (target p95 < 100 ms for queries).
- Daemon crash-free sessions; orphan-process incidents (target 0).
- Protocol contract test coverage; SDK client smoke coverage (embedded + daemon);
  daemon memory with multiple clients.
- TUI v1 compatibility: zero snapshot/legacy-CLI regressions during v1.1.

## 10. Open questions

- ~~Hook configuration shape~~ Resolved (v1.1): `[hooks].commands` is a list of
  argv-template strings (no shell) plus optional `webhook_url`, `timeout`, and
  `retries`; disabled by default; documented in
  [`docs/contracts/hooks.md`](../contracts/hooks.md).
- ~~Windows pause when native suspension is unavailable~~ Resolved (v1.1):
  `capabilities.pause_resume=false` and `item.pause` returns `unsupported`;
  cancel/retry remain available, with no automatic stop/`--continue` fallback.
- ~~`yoinkd` alias~~ Resolved (v1.1): real entry point
  (`yoink_engine.cli:daemon_main`) equivalent to `yoink serve`.
- ~~`yoink <URL>` one-shot scope~~ Resolved (v1.1): supported via attach to a
  running daemon or one-invocation embedded `EngineService`; explicit `--socket`
  is attach-only; legacy `yoinktui URL` is unchanged.
- ~~Early TUI engine adapter threshold~~ Resolved (v1.1): no early adapter is
  required; TUI remains behavior-frozen and migrates in-process in v1.2.
- Path migration: v1.1 keeps `yoinktui` config/data/state paths unchanged; the
  v1.2 decision on optional `yoink`-named paths with backward-compatible
  detection remains open (module 07 WS 07.6).
- What API/protocol additions from real v1.2 TUI/sidecar usage should be locked
  before the v2.0 desktop client depends on them?
