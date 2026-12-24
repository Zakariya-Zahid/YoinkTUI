# Module 10 — Quality: Tests, CI & Types

> Status: 🟢 stable (v1.1 platform/daemon coverage + coverage gates
> implemented) · Phase: 0/6 · Primary files: `tests/`,
> `pyproject.toml` tool config, `.github/workflows/`
>
> Remaining unchecked items are the optional nightly real-network job, keys
> contract/review-checklist process, and v1.2 TUI-migration/sidecar coverage
> (WS 10.7). WS 10.6 is implemented and verified green by Linux, macOS, and
> Windows CI.

## 1. Purpose

Own **confidence**: automated tests, static analysis, CI, and the workflows that
keep the codebase healthy as modules grow. This module **blocks** Phase 1 work.

## 2. Current state

- Automated `pytest` suite across backend and CLI/TUI: parser contract,
  models/coercions, selectors + merge fallback, config loader/precedence,
  presets, queue persistence/bulk clearing, multi-select queue actions, playlist
  quality caps, SQLite history, command builder, process control, probe/playlist
  probe, timecode/clips, markup escaping, packaging, formatters, headless CLI,
  NDJSON/exits, and snapshots.
- `ruff` (lint + format), `mypy`, `pre-commit`, and pytest config live in
  `pyproject.toml` / `.pre-commit-config.yaml`; all gates are green locally.
- CI runs on Linux and Intel macOS (`macos-15-intel`) for Python 3.12/3.13 with
  ruff/format/mypy, the full test suite + coverage, and coverage gates; snapshot
  artifacts upload on failure. A Windows job runs `tests/backend
  tests/engine tests/test_cli.py tests/test_packaging.py` (including engine
  service, process control, and named-pipe IPC); `tests/engine/test_windows_ipc.py`
  is skipped on POSIX. The packaging job builds both workspace wheels, checks
  combined and engine-only fresh-venv installs (entry points, package data,
  matching versions, and Textual/TUI-free engine imports). External
  Linux/macOS/Windows CI and packaging are green (run `51542029934`).
- `tests/engine/` covers protocol parsing/validation/forbidden params, Unix
  socket and Windows named-pipe framing/limits/permissions, daemon sessions and
  handshake/version/slow-client/concurrent-client behavior, `EngineService`
  lifecycle/recovery/queue/concurrency/controls/history, hooks
  (success/failure/timeout/retry/webhook/redaction), diagnostics logging/
  rotation/doctor/support-bundle redaction, engine CLI commands/exit codes/
  one-shot paths, compatibility shims, v1 store loading, lock coexistence,
  import/packaging boundaries, and process-control spaces/Unicode checks.
- TUI tests cover startup, missing dependencies, URL validation, duplicate
  submits, probe→format→download flows, queue/library/playlist/preset flows,
  multi-select queue and playlist actions, Esc semantics, and the action bar.
- **56 SVG snapshots** cover `UrlScreen`, `FormatScreen`, `DownloadScreen`
  (running/paused/complete), multi-item download, queue, library, playlist,
  preset modal, confirm modal, clip modal, startup error, and `ErrorModal`
  across two themes and two sizes.
- `docs/contracts/progress.md` and `navigation.md` (plus `selection.md`) are
  backed by tests.
- Coverage is measured via `coverage.py`/`pytest-cov` with `[tool.coverage]`
  config (`source = ["yoink_engine", "yoinktui"]`, overall gate ≥ 60%, engine
  package gate ≥ 80%). Local verification: total coverage 83.1%, engine
  coverage 88%; `477 passed, 3 skipped` on Linux (skips are Windows-only);
  Linux/macOS/Windows CI and the wheel-packaging job are green.

## 3. Goals

- Every module has tests proportional to its risk.
- CI gates merges on tests + lint + types.
- Regressions in the UI are caught by snapshot tests.

**Non-goals:** 100% coverage vanity metrics.

## 4. Workstreams

### WS 10.1 — Harness & tooling — **[P0]**
- [x] Add `pytest`, `pytest-asyncio`, `pytest-textual-snapshot` (or
      `textual`'s snapshot fixture) as dev deps under `[dependency-groups]`.
- [x] Configure `[tool.pytest.ini_options]` (paths, asyncio mode, markers).
- [x] Add `ruff` (lint + format) and `mypy`/`pyright`; wire `[tool.ruff]`,
      `[tool.mypy]`.
- [x] Add `pre-commit` with ruff + basic hygiene hooks.

### WS 10.2 — Unit tests — **[P0]**
- [x] `tests/backend/test_progress_parser.py` — the field contract
      (incl. the `total_bytes == NA` YouTube case, fixed regression).
- [x] `tests/backend/test_formats.py` — `MediaInfo.from_dict` coercions
      (`NA`, `None`, `0`, floats), derived properties.
- [x] `tests/backend/test_selectors.py` — `video_selector` / `audio_selector`
      plus the mkv→mp4 merge fallback.
- [x] `tests/backend/test_control.py` — pause/resume/cancel against a real
      `sleep` process group.
- [x] `tests/backend/test_command.py` — `_build_cmd` emits expected args.
- [x] Extra: `test_config.py`, `test_errors.py`, `test_probe.py`,
      `test_timecode.py`, `test_cli.py`, `test_packaging.py`,
      `test_formatters.py`.

### WS 10.3 — TUI tests — **[P0]**
- [x] Smoke test: app boots, `UrlScreen` renders, no exceptions.
- [x] `run_test()` flow tests: submit URL (fake probe) → `FormatScreen` →
      start download (fake download) → dashboard states.
- [x] Snapshot tests for `UrlScreen`, `FormatScreen`, `DownloadScreen`
      (running/paused/complete), multi-item download, queue, library, playlist,
      preset modal, confirm modal, clip modal, startup error, and `ErrorModal`,
      across 2 themes + 2 sizes (56 snapshots, clock/time frozen in tests).
- [x] Regression test for the action-bar buttons and probe status.

### WS 10.4 — CI — **[P0]**
- [x] GitHub Actions matrix: Python 3.12/3.13 × Linux/macOS.
- [x] Steps: install (`uv sync`), `ruff check`, `ruff format --check`,
      `mypy`, `pytest`.
- [x] Snapshot artifact upload on failure.
- [x] Extra: wheel build + fresh-venv install + `--version`/data-file check.
- [ ] Optional: nightly job against real yt-dlp for a known public URL.

### WS 10.5 — Coverage & policy — **[P1]**
- [x] Coverage reporting; engine package target ≥ 80%, overall ≥ 60%; both
      gates enforced in CI and locally.
- [~] `docs/contracts/` (progress, navigation, keys) are tested contracts
      (progress/navigation/selection covered; a keys contract test is still
      TODO).
- [ ] A bug fixed ⇒ a test added (enforced by review checklist).

### WS 10.6 — v1.1 platform, daemon, and diagnostics coverage — **[P0]**
- [x] Add `windows-latest` to CI for core tests, engine service, process
      control, and named-pipe IPC (keep Linux/macOS as full snapshot jobs;
      Windows runs the non-snapshot core/engine/CLI/packaging set). Confirmed
      green in run `51542029934`.
- [x] Add integration tests for Unix socket and Windows named pipe transports:
      handshake/version mismatch, commands/events, malformed/oversized
      messages, slow clients, concurrent clients, idle timeout, shutdown.
- [x] Add process-control tests for cancel-while-paused, process-tree cleanup,
      and Windows pause/resume capability/fallback guards using helper
      subprocesses; Windows CI exercises the native branch.
- [x] Add tests for completion hooks
      (success/failure/timeout/missing-command/quoting/retry/webhook/redaction),
      engine queue concurrency, and daemon shutdown/restart recovery.
- [x] Add support-bundle tests proving cookies, proxy credentials, auth headers,
      tokens, webhook/config secrets, and raw environment secrets are redacted.
- [x] Add upgrade tests loading v1.0 queue/history/config data and a
      single-writer/import-boundary test for engine orchestration and v1 TUI
      coexistence.
- [x] Enforce coverage gates in CI: engine ≥ 80%, overall ≥ 60%; keep the
      optional nightly real-network yt-dlp job (WS 10.4) separate from required
      CI.

### WS 10.7 — v1.2 adoption, migration, and sidecar coverage — **[P0]**
- [ ] Add TUI engine-migration parity tests: existing snapshots/flows remain
      unchanged; queue/history writes go through the single engine writer.
- [ ] Add v1.0 → v1.1 → v1.2 queue/history/config migration and concurrent
      client tests.
- [ ] Add standalone engine sidecar smoke tests on Linux/macOS/Windows:
      start/handshake/version, queue download with fake yt-dlp, events,
      shutdown, corrupted/crash recovery, paths with spaces/Unicode.
- [ ] Add tests for clipboard watcher (fake provider/dedupe/confirmation,
      moved from WS 10.6) and shell completions.
- [ ] Add engine protocol compatibility/contract tests across protocol v1 and
      client SDK usage.
- [ ] Keep coverage gates green in all platform jobs.

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M1 — Harness | WS 10.1 | `uv run pytest` runs; ruff+mypy configured |
| M2 — Core tests | WS 10.2–10.3 | Parser/model/control + boot + flow tests green |
| M3 — CI gate | WS 10.4 | PRs blocked on red CI |
| M4 — Snapshots | WS 10.3 | Visual regressions caught per screen |
| M5 — Cross-platform & service (v1.1) | WS 10.6 | Windows CI green; daemon/IPC/diagnostics/concurrency covered |
| M6 — Adoption & sidecar (v1.2) | WS 10.7 | TUI migration parity + packaged sidecar smoke tests green |

## 6. Acceptance criteria

- A clean checkout runs the full suite locally in < 60 s.
- CI is required for merge; flaky tests are quarantined, not ignored.
- Re-introducing the progress field-shift bug fails CI.
- Windows CI covers process control and named-pipe IPC; backend coverage stays
  at or above 80% and overall at or above 60%.
- v1.2 migration and sidecar tests prove TUI parity, single-writer storage, and
  standalone executable behavior on all three platforms.

## 7. Dependencies

- All code modules (tests target them). Blocks confidently shipping Phase 1+;
  v1.1 daemon/diagnostics tests depend on modules 12 and 13; v1.2
  migration/sidecar tests depend on modules 03, 05, 08, 11, and 13; v2.0
  desktop tests depend on module 14.

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Snapshot flakiness (timing/theme) | Freeze clock, pin theme, deterministic sizes |
| Slow TUI tests | Small fake event streams; mark `slow` |
| Test maintenance burden | Test contracts & public APIs, not internals |
| Cross-OS snapshot/timing differences | Platform-specific CI jobs with deterministic fakes; quarantine flakes |
| Daemon tests leak sockets/processes | Temp runtime dirs, fixtures with guaranteed cleanup/timeouts |
| Sidecar tests depend on host Python/tools | Self-contained executable tests on clean CI VMs; fake yt-dlp/ffmpeg fixtures |

## 9. Metrics

- Coverage (backend / overall); CI duration; flake rate (target 0).

## 10. Open questions

- `pytest-textual-snapshot` vs. `app.export_screenshot()` SVGs in-repo?
- Do we test against real network in nightly only? Resolved: keep real-network
  yt-dlp checks in an optional nightly job separate from required CI (WS 10.4);
  required CI remains deterministic/offline.
