# Module 05 — Download Manager & Queue

> Status: 🟢 v1.0 stable; v1.1 engine queue/concurrency implemented · Phase:
> 2/6 · Primary files: `packages/engine/src/yoink_engine/queue.py`,
> `service.py`, `src/yoinktui/tui/widgets.py` (`DownloadDashboard`,
> `DownloadQueueItem`, `StatTile`), `src/yoinktui/tui/screens.py`
> (`DownloadScreen`, `QueueScreen`, `PlaylistScreen`)
>
> Remaining unchecked items are single-item polish and P1/P2 automation. WS 05.5
> is implemented for engine clients in v1.1; TUI screen migration to these
> controls lands in v1.2 (WS 03.6).

## 1. Purpose

Own the **download experience**: the Steam-style dashboard, per-stream queue,
live stats, pause/resume/cancel, completion, and multi-item queue management.

## 2. Current state

- `DownloadScreen` hosts `DownloadDashboard`: header + status pill, per-stream
  `DownloadQueueItem` rows with mini progress bars, 5 `StatTile`s
  (SPEED/ETA/PEAK/ELAPSED/DISK FREE), overall progress bar, and an activity log.
- Controls: Pause/Resume + Cancel buttons, `P`/`Space`/`Esc` bindings.
- States: CONNECTING → DOWNLOADING → PAUSED → PROCESSING → COMPLETE/FAILED.
- Two-pass (video then audio) overall progress; audio-only single pass.
- On completion: `Cancel` becomes `Close`, auto-dismiss after 6 s.
- `DownloadScreen` accepts a list of `QueueItem`s and processes them
  sequentially; each item has its own policy snapshot and history record.
- Multi-item mode adds a queue-aware item list above the per-stream rows, with
  per-item status and current-item progress; one failure continues the queue.
- `QueueScreen` reviews, retries, removes, clears, and starts/resumes queued
  items; it supports multi-select with bulk actions for the selected rows and
  “Remove all” clears the entire queue after confirmation.
- `PlaylistScreen` queues every entry from a flat playlist probe and can apply
  Video+Audio, Video Only, or Audio Only to the whole batch. It also supports
  multi-select so only chosen entries are queued; a quality selector applies
  Best available or a resolution cap (2160p–240p) to queued entries.
- Queue state is persisted to `$XDG_DATA_HOME/yoinktui/queue.json`; running
  items become `interrupted` on restart and are offered for resume.
- Completion writes history through `LibraryStore`; pause/resume/cancel are
  still single-item controls (no per-item cancel or concurrency yet).
- v1.1 engine path: `EngineService` owns engine queue execution, atomic
  persistence, per-item pause/resume/cancel/retry/remove, history writes,
  completion hooks, event fan-out, and bounded concurrency
  (`[download].max_concurrent_downloads`, default 1, 1–16). Engine CLI, daemon,
  and Python SDK share this path; legacy `yoinktui` `DownloadScreen._dl` still
  owns its separate TUI queue worker until its v1.2 migration (WS 03.6). A
  single-writer lock (`<data>/engine.lock`) prevents concurrent writes to the
  shared queue/history.

## 3. Goals

- A reliable, single-item download manager (done, keeps improving).
- A **queue** for multiple items (playlists, batch selections).
- Clean hand-off to the library/history module.

**Non-goals:** engine policy (01), format choice (04).

## 4. Workstreams

### WS 05.1 — Single-item polish — **[P0]**
- [x] Pause button disabled while `PROCESSING` / finished.
- [ ] Speed sparkline / history for the last N seconds (visual rate context).
- [ ] "Open folder" / "Copy path" actions on completion.
- [x] Persist the last download result into history (module 08).
- [x] Keep elapsed ticking consistent with real progress; paused time is
      excluded and the clock resets per queue item (post-processing covered).

### WS 05.2 — Queue model — **[P1]**
- [x] `DownloadQueue` in the shell/backend with items: pending/running/done/failed.
- [~] Legacy TUI v1 processes items sequentially; failures continue the queue.
      Retry is available from `QueueScreen`; per-item skip/cancel is not there.
      Engine clients have bounded concurrency and per-item controls via
      `EngineService` (WS 05.5, implemented); TUI v1 stays functional separately
      until its v1.2 migration (WS 03.6).
- [x] Queue-aware dashboard: item list with statuses, current item highlighted.
- [x] Playlist expansion (`--flat-playlist` probe) feeding the queue.
- [x] Playlist queue modes (Video+Audio, Video Only, Audio Only).
- [x] Playlist quality cap (Best available, 2160p–240p).
- [x] Persist the queue so an interrupted app can resume (module 08).

### WS 05.3 — Controls & automation — **[P1]**
- [-] Optional concurrency (N active items) — moved to WS 05.5 (v1.1).
- [~] Global rate limit is config-driven; scheduled start / "download later" is not.
- [-] Notifications on completion — moved to WS 05.5 / module 09 WS 09.4 (v1.1).
- [~] Clear finished / remove selected / remove all / retry all failed via
      `QueueScreen`; multi-select bulk actions are implemented, keyboard
      reordering is not.

### WS 05.4 — Diagnostics in the dashboard — **[P2]**
- [ ] Show the exact yt-dlp command (debug panel, opt-in).
- [ ] Show selected format id / container / output path.
- [ ] Copyable error block on failure.

### WS 05.5 — Engine-owned queue & concurrency (v1.1) — **[P0]**
> TUI v1 remains functional on its existing path in v1.1; rendering the queue
> from engine snapshots/events lands in v1.2 (WS 03.6).
- [x] Move engine queue execution, item status transitions, persistence, and
      history writes into `EngineService` (module 13); legacy TUI v1 remains a
      separate product path with a single-writer/coexistence guard.
- [x] Implement bounded concurrency via `download.max_concurrent_downloads`
      (default 1, validated maximum 16) with stable ordering and per-item
      status.
- [x] Support per-item pause/resume/cancel/retry/remove and bulk-compatible
      queue operations through the shared engine client, including while other
      items are active (engine RPC covers per-item controls; bulk UI actions
      remain v1.2 TUI work).
- [x] Expose queue snapshots and normalized events through the engine client and
      local protocol (including reconnect/resync) for CLI, daemon, future TUI,
      and GUI clients.
- [x] Ensure a failure or cancelled item does not block remaining queued items;
      interrupted items recover consistently after restart.
- [x] Trigger completion/failure hooks from the engine after state is saved;
      a hook failure must not mark a successful download as failed.
- [x] Add queue concurrency, pause-one/cancel-another, shutdown, and
      engine-client parity tests.

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M1 — Solid single item | WS 05.1 | No dead controls; completion writes history |
| M2 — Queue | WS 05.2 | ≥ 10 items queue + playlist works, resumable |
| M3 — Automation | WS 05.3–05.4 | Rate limit, bulk actions, retries, debug view |
| M4 — Engine-owned queue (v1.1) | WS 05.5 | Engine queue runs in `EngineService` with optional concurrency and per-item control; TUI v1 unchanged |

## 6. Acceptance criteria

- Pause/resume/cancel never leave a stuck dashboard or orphan process.
- A playlist of N items downloads sequentially with correct per-item status.
- With concurrency enabled, up to N items run while ordering, status, pause,
  cancel, and failure recovery remain correct.
- Engine queue/control works through CLI/daemon/client SDK in v1.1; TUI v1
  remains behavior-unchanged until its v1.2 migration.
- Queue survives an app restart (resume within history module).

## 7. Dependencies

- Module 01 (control/events), 03 (state), 08 (persistence), 09 (notify hook),
  13 (engine service/daemon).

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Queue state vs. UI drift | Single `EngineService` owner; clients render/control through SDK; TUI migrates in v1.2 |
| Concurrency complicates pause/cancel | Per-item control handles; start sequential, add concurrency behind config; stress tests |
| TUI v1 and engine write the same queue/history | Single-writer/coexistence lock; v1.2 TUI migration; storage compatibility tests |
| Large playlists | Cap + streaming add, virtualised list |

## 9. Metrics

- Median keystrokes to start a download.
- Queue completion rate; retry rate; per-item failure reasons.

## 10. Open questions

- Should finished items auto-dismiss from the dashboard or stay in a list?
- Do we allow reordering on completion or only while pending?
