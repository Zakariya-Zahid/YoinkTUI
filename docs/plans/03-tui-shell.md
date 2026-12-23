# Module 03 — TUI Shell & Navigation

> Status: 🟢 v1.0 stable (v1.1 behavior-frozen; v1.2 engine migration pending)
> · Phase: 1/6 · Primary files: `src/yoinktui/app.py`,
> `src/yoinktui/tui/screens.py`, `src/yoinktui/tui/__init__.py`
>
> Remaining unchecked items are P1 shell extensibility and lifecycle polish
> (screen registry, command palette, confirm-on-quit, tiny-terminal handling).
> v1.1 keeps the TUI functional as a separate, behavior-frozen product and does
> not attach to the daemon; no early engine adapter was landed, so full
> in-process migration remains WS 03.6 (v1.2) with no visible UX change.

## 1. Purpose

Own the **application shell**: the `App` object, screen routing, global
bindings, application state, and the URL-input entry point.

## 2. Current state

- `YoinkTUIApp` pushes `UrlScreen` on mount; `CSS_PATH="tui/app.tcss"`.
- Flow: `UrlScreen` → (`probe`) → `FormatScreen` → (`download`) → `DownloadScreen`
  → pop back to `FormatScreen`; `ErrorModal` for hard failures.
- `UrlScreen` also opens `PlaylistScreen`, `QueueScreen`, and `LibraryScreen`;
  `PlaylistScreen` can replace itself with `QueueScreen`, and startup opens the
  queue automatically when resumable items exist.
- `UrlScreen` shows an inline spinner while probing (no modal), disables the
  input, and validates/pastes-cleans URLs before probing.
- `AppConfig` and `AppState` are **per-instance** values; `AppState` tracks the
  last/current URL, current `MediaInfo`, selected format, mode, and the
  persistent `DownloadQueue`.
- Last URL is persisted in a small state JSON and pre-filled on relaunch;
  history and queue live in the module 08 stores.
- Missing yt-dlp/ffmpeg opens `StartupErrorScreen` before the URL screen.
- Duplicate-submit guards prevent stacked screens; focus is restored after pops.
- The screen graph and Esc semantics are documented in
  `docs/contracts/navigation.md` and covered by `tests/tui/test_navigation.py`.
- Config-driven theme (`dark`/`light`/Textual theme name) is applied on startup.
- v1.1 product split: the TUI stays a separate, behavior-frozen terminal
  product and remains fully functional on its existing path. `yoinktui.backend.*`
  imports are compatibility shims over `yoink_engine`; `DownloadScreen` still
  owns its local queue worker. A shared single-writer lock (`engine.lock`)
  prevents the TUI and an engine daemon/CLI from writing shared stores at the
  same time.
- v1.2 target: `DownloadScreen` and `QueueScreen` become views over
  `EngineService` (module 13) in-process rather than running their own queue
  worker; `AppState.queue` is no longer the execution owner.

## 3. Goals

- Predictable, extensible navigation with an explicit app state object.
- No shared mutable global state.
- Consistent back/cancel semantics across screens.

**Non-goals:** download mechanics (01), widget internals (04, 05).

## 4. Workstreams

### WS 03.1 — App state & config ownership — **[P0]**
- [x] Replace the class-level `AppConfig` with a per-instance value created in
      `__init__` (accept overrides for tests/CLI).
- [x] Introduce an `AppState` object (current `MediaInfo`, selected format,
      mode, last/current URL) to decouple screens.
- [x] Move config loading to module 07 and inject it here.

### WS 03.2 — Navigation contract — **[P0]**
- [x] Define a documented screen graph and back-stack rules
      (`docs/contracts/navigation.md`).
- [x] Guarantee `Esc` semantics per screen (quit / back / cancel) and test them.
- [x] Prevent duplicate pushes (double-submit, rapid Enter).
- [x] Restore focus to the right widget after each pop.

### WS 03.3 — Entry point hardening — **[P0]**
- [x] Validate URL input before probing (scheme, whitespace, paste cleaning).
- [x] Disable the input while probing; show inline errors instead of stacking modals.
- [x] Remember the last URL (state file until module 08) and pre-fill on relaunch.

### WS 03.4 — Shell extensibility — **[P1]**
- [ ] Screen registry + typed `ScreenResult` so `push_screen(...)` callbacks
      replace ad-hoc `pop_screen` calls.
- [ ] Global command palette (`Ctrl+P`) listing actions.
- [ ] Central `notify()` service replacing per-screen `StatusToast`.

### WS 03.5 — Lifecycle & teardown — **[P1]**
- [x] Stop all timers/workers on screen unmount (probe cancellation, elapsed
      tick guard, download process-group cancel).
- [~] Quitting mid-download leaves an `interrupted` queue item/history record;
      there is no confirm-on-quit dialog yet.
- [~] Layouts are snapshot-tested at 100×30 and 120×40; sub-100-column handling
      still needs work (see 06, 12).

### WS 03.6 — Shared engine client migration (v1.2) — **[P0]**
> v1.1 keeps the TUI behavior-frozen and functional; no early adapter is
> required. Full migration and adoption are v1.2.
- [ ] Own/start/stop in-process `EngineService` (via `yoink_engine`) from the app
      shell; inject the shared client into screens. Attaching to a separate
      daemon is optional, not the default.
- [ ] `DownloadScreen` renders engine snapshots/events and sends pause/resume/
      cancel commands; remove the screen-local queue-download worker.
- [ ] `QueueScreen`, `PlaylistScreen`, and `LibraryScreen` issue commands through
      the shared client and refresh from service events.
- [ ] Preserve existing screen flows, Esc semantics, and snapshot behavior with
      zero snapshot diffs; add service-backed smoke/parity tests.
- [ ] Switch queue/history writes to the engine as the single writer while
      preserving existing v1 config/data compatibility and migration behavior.
- [ ] Integrate opt-in clipboard watch (module 09 WS 09.5) without duplicate
      submissions.
- [ ] Add graceful shutdown that drains/cancels the engine and flushes stores.

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M1 — State hygiene | WS 03.1 | Two app instances never share config/state |
| M2 — Navigation rules | WS 03.2–03.3 | Documented + tested back/cancel behaviour |
| M3 — Extensible shell | WS 03.4–03.5 | Palette + typed results + clean teardown |
| M4 — Engine-backed TUI (v1.2) | WS 03.6 | Screens contain no download/queue execution code; UX/snapshots unchanged |

## 6. Acceptance criteria

- `Esc` from every screen does the documented thing (tested).
- Rapid double-submit cannot push two `FormatScreen`s.
- App exits cleanly mid-download with no orphan process and no traceback.
- Engine migration (v1.2) produces no visible behavior/snapshot changes and
  leaves a single queue/history writer.

## 7. Dependencies

- Module 07 (Config), Module 08 (last URL/history), Module 10 (navigation tests),
  Module 13 (engine service/client SDK).

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Screen coupling grows | `AppState` + typed results, review per PR |
| Timer leaks on pop | Central lifecycle tests |
| Modal stacking | Inline status for retryable errors |
| Engine migration changes TUI behavior | Behavior freeze; snapshot/flow parity tests; optional early adapter in v1.1 |

## 9. Metrics

- Screen-navigation test coverage.
- Crashes attributed to shell/lifecycle (target 0).

## 10. Open questions

- Single-window with panes vs. stacked screens long-term?
- Do we offer optional daemon attachment from the TUI after v1.2, or keep it
  in-process only?

Resolved by ADR 0002/0003 and the v1.1 M0 decisions: the TUI stays a separate
behavior-frozen product in v1.1 with no daemon attachment or early adapter
required, and migrates to the in-process `EngineService` in v1.2; the shell
owns the client lifecycle, not download execution.
