# Module 08 — History, Library & Persistence

> Status: 🟢 v1.0 stable; v1.1 engine history writes/queries implemented ·
> Phase: 2/6 · Primary files:
> `packages/engine/src/yoink_engine/library.py`, `queue.py`, `locks.py`,
> `src/yoinktui/tui/screens.py` (`LibraryScreen`, `QueueScreen`),
> `docs/adr/0001-history-store.md`
>
> Remaining unchecked items are UI-state persistence, retention/export, and
> richer library filters. WS 08.6 is implemented for engine clients in v1.1;
> TUI v1 adoption follows in v1.2 (WS 03.6).

## 1. Purpose

Own **what persists between sessions**: download history, resumable queue,
last-used URL/settings, and a browse-able library of downloaded media.

## 2. Current state

- SQLite history at `$XDG_DATA_HOME/yoinktui/library.db` (WAL, versioned
  schema, one lock-guarded connection) records start/finish/fail/cancel and
  interrupted runs. See `docs/adr/0001-history-store.md`.
- The persistent queue lives at `$XDG_DATA_HOME/yoinktui/queue.json`; startup
  opens `QueueScreen` when resumable (pending/interrupted/failed) items exist.
- `LibraryScreen` lists and searches history, shows a detail pane, opens files
  or folders, copies URLs, re-downloads, and deletes records. Missing files are
  flagged lazily.
- `DownloadScreen` writes history from its worker thread, so the UI never waits
  on disk I/O. Records include URL, title, uploader, format id, container,
  path, size, status, timestamps, duration, average speed, mode, and clip.
- v1.1 engine path: `EngineService` owns history writes for engine clients
  (engine CLI, daemon, SDK) using the same SQLite schema at
  `$XDG_DATA_HOME/yoinktui/library.db`, including interrupted recovery on
  daemon shutdown/restart and query methods over the local protocol
  (`history.list`, `history.get`, `history.stats`). `yoink_engine.locks`
  (`<data>/engine.lock`, mode `0600`) prevents the engine and legacy TUI from
  writing the shared stores concurrently. The TUI v1 path stays functional;
  v1.2 migrates the TUI screens to the engine with no visible UX change.
- UI state persistence beyond the last URL/theme and retention/export are not
  implemented yet.

## 3. Goals

- A durable, queryable history of downloads.
- Resume interrupted downloads and the queue after a restart.
- A library screen to find and act on past downloads.

**Non-goals:** media playback; we surface files and open them in the OS.

## 4. Workstreams

### WS 08.1 — Storage layer — **[P1]**
- [x] Choose SQLite for `$XDG_DATA_HOME/yoinktui/`; document the decision
      (`docs/adr/0001-history-store.md`).
- [x] Schema: id, url, title, uploader, format_id, container, path, size,
      status, started_at, finished_at, duration_s, avg_speed, error_reason,
      mode, section.
- [x] Migration/versioning (`PRAGMA user_version`) and safe concurrent writes
      (WAL + `RLock`, `check_same_thread=False`).

### WS 08.2 — Recording downloads — **[P1]**
- [x] Write a record on start and update on finish/fail/cancel/interrupted.
- [~] Record the selected format, container, mode, and clip for
      reproducibility; the exact argv is not stored yet.
- [x] Handle moved/deleted files (verify existence lazily in the library).

### WS 08.3 — Library screen — **[P1]**
- [x] List with search (title/uploader/URL), newest-first sort, and detail pane.
- [x] Actions: open file, open folder, re-download, copy URL, delete record.
- [x] Broken-file detection and cleanup (delete record; no automatic file sweep).

### WS 08.4 — Resume & persistence of UI state — **[P2]**
- [x] Persist the download queue and resume pending/interrupted items on launch.
- [~] Remember last URL and theme; last mode/profile and layout are not persisted.
- [x] Offer the interrupted queue automatically on startup (`QueueScreen`).

### WS 08.5 — Stats & retention — **[P2]**
- [x] Aggregate stats backend (`total`, `done`, `failed`, `interrupted`, bytes).
- [ ] Stats UI, retention policy / vacuum, export to CSV/JSON.

### WS 08.6 — Service integration (v1.1) — **[P0]**
> TUI v1 keeps its existing path/behavior through v1.1; migrating
> `LibraryScreen`/`QueueScreen` writes and queries to the engine lands in v1.2
> (WS 03.6).
- [x] Make `EngineService` the only writer for engine-client
      start/finish/fail/cancel/interrupted history records (engine CLI, daemon,
      SDK); keep the existing SQLite schema and v1 config/data paths compatible.
- [x] Enforce a single-writer/coexistence guard (`StoreLock` at
      `<data>/engine.lock`) between the engine and the legacy TUI v1 store path
      until the v1.2 TUI migration.
- [x] Expose history query methods (`list`, `get`, `stats`, search/status
      filters, limit/offset pagination) through the engine client and local
      protocol without changing the SQLite schema.
- [x] Ensure daemon/shutdown/recovery paths mark running records `interrupted`
      and that queries remain consistent while workers write.
- [x] Add upgrade/compatibility tests for existing v1.0 history databases and
      multi-client query tests.

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M1 — Store | WS 08.1–08.2 | Every download recorded and queryable |
| M2 — Library UI | WS 08.3 | Browse/search/act on history |
| M3 — Resume | WS 08.4–08.5 | Queue + UI state survive restart |
| M4 — Engine integration (v1.1) | WS 08.6 | Engine is the writer for engine clients, queryable over local RPC, v1.0 data compatible; TUI adoption in v1.2 |

## 6. Acceptance criteria

- Killing the app mid-download yields a "was interrupted" record on next launch.
- Library search returns in < 50 ms for 10k records.
- History writes never block the UI thread.
- Engine clients share one history writer and can query it over local RPC;
  v1.0/v1.1 databases migrate/load without data loss through the TUI v1.2
  migration.

## 7. Dependencies

- Module 03 (state), 05 (queue events), 07 (data path), 10 (store tests), 13
  (engine service/local API).

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Schema churn | Versioned migrations from day one |
| PII/privacy (URLs) | Local-only, no telemetry; documented + deletable |
| DB corruption | WAL mode, backups, integrity check command |
| Legacy TUI v1 and engine write concurrently | Single-writer/coexistence guard; backup/migration tests; TUI joins engine in v1.2 |

## 9. Metrics

- Records written vs. downloads completed (should match).
- Resume success rate.

## 10. Open questions

- SQLite vs. append-only JSONL for simplicity?
- Should history be opt-in for privacy-conscious users?
