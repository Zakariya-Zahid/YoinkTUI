# Module 12 — Performance, Resources & Diagnostics

> Status: 🟡 in progress — v1.1 logging/diagnostics implemented; perf budgets
> and error-surfacing work remain · Phase: 4/6 · Primary files: all;
> `packages/engine/src/yoink_engine/log.py`, `diagnostics.py`; `--doctor`,
> `--verbose`, `--no-log`, `--support-bundle`
>
> v1.1 P0 scope (WS 12.4) is implemented: structured rotating redacted logging,
> `--verbose`/`--no-log`, expanded doctor output, and redacted support bundles
> for the legacy TUI, engine CLI, and daemon. Contracts live in
> [`docs/contracts/diagnostics.md`](../contracts/diagnostics.md). Remaining
> unchecked items are WS 12.1–12.3/12.5 performance, load, and UI error
> surfacing work.

## 1. Purpose

Own **how the app behaves under load and when things go wrong**: speed, memory,
resource limits, logging, and the support surface that makes bugs fixable.

## 2. Current state

- All I/O is off the UI thread (`@work(thread=True)`), robust non-blocking baseline.
- `yoink_engine/log.py` provides rotating redacted logs under
  `<data>/logs/yoink.log` (`[logging]`: level/enabled/max_bytes/backup_count),
  `RedactingFormatter`, `--verbose` console/file DEBUG mirroring, `--no-log`
  opt-out, `YOINK_LOG_LEVEL`/`YOINK_LOG_ENABLED` (legacy `YOINKTUI_*` aliases,
  `YOINK_*` wins), and `DEBUG=yoink`.
- `yoink_engine/diagnostics.py` implements expanded `yoink --doctor` /
  `yoinktui --doctor` (versions, paths, logging, cookie-source presence only,
  daemon status at the configured socket/pipe, terminal hints, redacted last
  error) and `yoink --support-bundle [PATH]` / `yoinktui --support-bundle
  [PATH]` writing a mode-0600 `tar.gz` with manifest/doctor/redacted
  config/queue summary/history summary/allowlisted environment/last error/
  redacted logs (bounded size), with no network access.
- Redaction covers cookies paths/contents, proxy credentials, auth headers,
  tokens, URL query/fragment/userinfo, PEM blocks, secret yt-dlp flags, and
  secret-named environment variables; the full contract is documented in
  [`docs/contracts/diagnostics.md`](../contracts/diagnostics.md).
- Typed errors (`DownloadError` + `ErrorReason`) map root causes (disk, network, auth, not found, geo, muxing) to actionable user hints.
- Stall/timeout detection actively terminates stalled transfers with `stall_timeout`.
- Thumbnails render via `textual-image` with terminal protocol fallback.
- Responsive layout handles 80×24 up to ultrawide without crashing.
- Engine CLI/daemon logs rotate/redact through the same layer and daemon
  diagnostics are exposed via `status`/`doctor`; WS 12.1–12.3/12.5 performance,
  load, and UI error-surfacing work remains open.

## 3. Goals

- Snappy UI and bounded memory on large inputs (long playlists, huge thumbnails).
- Actionable diagnostics and logs a user can attach to a bug report.
- Graceful degradation instead of crashes.

**Non-goals:** premature micro-optimisation.

## 4. Workstreams

### WS 12.1 — Responsiveness budget — **[P1]**
- [ ] Measure and document cold start (< 400 ms target) and per-event UI cost.
- [ ] Coalesce high-frequency progress updates (throttle repaint to ~10 Hz).
- [ ] Ensure the event loop never does file/network/syscalls.
- [ ] Profile snapshot rendering for the dashboard.

### WS 12.2 — Memory & resources — **[P1]**
- [ ] Cap thumbnail dimensions before decode; free after display.
- [ ] Run yt-dlp with bounded concurrency (module 01) and no unbounded buffers.
- [ ] Bound activity-log retention and queue size.
- [ ] Stop all timers/workers on screen unmount; add a leak test.

### WS 12.3 — Robustness under load — **[P1]**
- [ ] Large playlists: stream items into the queue, don't materialise all.
- [ ] Disk-full handling (check free space before start; typed `DISK` error).
- [ ] Slow/flaky network: stall timeout, retry, clearer status.
- [ ] Tiny/giant terminals: responsive layout (module 06) + no crashes.

### WS 12.4 — Logging & diagnostics (v1.1) — **[P0]**
- [x] Add structured logging (`yoink_engine/log.py`) writing rotating logs under
      the shared data directory (`logs/`), used by the legacy TUI, engine CLI,
      and daemon; support `--no-log`/config opt-out and bounded retention
      (size/count).
- [x] Add `--verbose` and `YOINK_LOG_LEVEL` (plus legacy `YOINKTUI_LOG_LEVEL`
      and `DEBUG=yoink`) to raise console/file verbosity without polluting
      normal stdout; daemon has its own `--log-level` flag and rotating file.
- [x] Implement a redaction contract: never log/export cookie contents, proxy
      credentials, auth headers, tokens, or raw environment secrets; redact URL
      query/fragment/userinfo secrets, PEM blocks, secret flag values, and
      sensitive config values. Documented in
      [`docs/contracts/diagnostics.md`](../contracts/diagnostics.md).
- [x] Implement `yoink --support-bundle [PATH]` and legacy
      `yoinktui --support-bundle [PATH]`: mode-0600 tar.gz containing manifest,
      redacted config/doctor, recent rotated logs, platform/Python/yt-dlp/ffmpeg
      versions, engine/protocol version, daemon/IPC status, queue/history
      summary, allowlisted environment, and last error; prints output path and
      never requires network access.
- [x] Expand `yoink --doctor` and legacy `yoinktui --doctor` with
      Python/platform details, log/last-error/bundle paths, daemon socket status,
      engine/protocol version details, terminal capability hints, cookie-source
      presence, and redacted last error.
- [x] Add redaction, rotation, verbose, daemon-log, support-bundle, and CLI/TUI
      compatibility tests (module 10).

### WS 12.5 — Error surfacing — **[P1]**
- [ ] Wire the module 01 taxonomy into the UI: reason + hint + "copy details".
- [ ] Distinguish retryable vs. fatal; offer retry inline.
- [ ] Never lose the underlying stderr — keep it in the log and the bundle.

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M1 — Diagnostics first (v1.1) | WS 12.4 | Rotating logs, `--verbose`, expanded `--doctor`, and redacted `--support-bundle` ship |
| M2 — Budgets | WS 12.1–12.2 | Cold start target met; no timer leaks |
| M3 — Load-safe | WS 12.3, 12.5 | 500-item playlist without OOM/hang |

## 6. Acceptance criteria

- Cold start ≤ 400 ms on a reference machine.
- Memory stays bounded during a 500-item playlist download.
- Any crash/error can be reported with a redacted support bundle containing no
  cookies, credentials, tokens, or raw environment secrets.
- TUI, CLI, and daemon logs rotate under the data directory and honor
  verbosity/opt-out settings.
- No orphaned timers/workers after leaving any screen.

## 7. Dependencies

- Module 01 (taxonomy/limits), 05 (queue volume), 06 (layout), 10 (perf tests),
  13 (daemon/service logging hooks), 09 (`--verbose`/support-bundle CLI).

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Perf work without measurement | Establish benchmarks before optimising |
| Logs leaking URLs/PII/credentials | Redaction contract + automated secret-leak tests in support bundle |
| Throttling hides progress | Keep final state accurate; throttle only repaint |
| Daemon logs grow unbounded | Rotating handler + retention limits shared with CLI/TUI |

## 9. Metrics

- Cold start ms; idle CPU %; peak RSS; leak-test pass; support-bundle success.

## 10. Open questions

- ~~Opt-in anonymous telemetry, or strictly local diagnostics?~~ Resolved for
  v1.1: strictly local diagnostics; no network/telemetry in logs, doctor, or
  support bundles. Revisit only if a future release proposes opt-in telemetry
  under the security/ADR process.
- What is the reference machine/hardware for perf targets?
