# Changelog

All notable changes to Yoink (Yoink Engine and Yoink TUI) are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] — "Engine Foundation" — 2026-12-24

v1.1.0 introduces the standalone Yoink Engine and local API while keeping the
v1 terminal app functional and behavior-compatible. Legacy `yoinktui` behavior
(including the v1.0.1 thumbnail renderer fix, now exposed via the shared
`image_mode` setting) and v1.0/v1.0.1 config/queue/history paths remain
compatible.

### Added

- **Standalone engine workspace package** `yoink-engine`
  (`packages/engine/src/yoink_engine/`): `EngineService` owns engine queue
  execution, worker lifecycle, atomic queue persistence, SQLite history writes,
  normalized events, per-item pause/resume/cancel/retry/remove, bounded
  concurrency (`[download].max_concurrent_downloads`, default 1, 1–16), crash/
  restart recovery, and completion hooks. The package has no Textual/TUI imports.
- **Local daemon + IPC**: `yoink serve` (foreground daemon with `--config`,
  `--socket`, `--log-level`, `--idle-timeout`, clean SIGINT/SIGTERM shutdown)
  and the real `yoinkd` entry-point alias. Versioned NDJSON v1.0 protocol over
  user-only Unix domain sockets (Linux/macOS, mode 0600, Linux peer-UID check) or
  Windows named pipes (`\\.\pipe\yoink-<user>`), with `hello` handshake/
  capabilities/version negotiation, bounded per-client queues with progress
  coalescing, slow-client isolation, idle/message timeouts, max line size,
  stale-socket cleanup, single-instance lock, and **no TCP listener**.
- **Engine CLI + Python SDK**: `yoink` commands for `status`, `probe`, queue
  list/get/add/probe/pause/resume/cancel/retry/remove (plus top-level control
  aliases), history list/show/stats, `download`/`<URL>` one-shot (attach to a
  running daemon at the default endpoint or embed `EngineService` for that
  invocation; explicit `--socket` is attach-only), `doctor`, `support-bundle`,
  `--print-config`/`--write-default-config`, `--json`/`--quiet`, `--verbose`/
  `--no-log`, and structured exit codes. `EmbeddedEngineClient` and
  `RemoteEngineClient` share one typed SDK with event listeners, wait helpers,
  reconnect/resync, and disconnect notifications.
- **Configuration (v1.1)**: `[download].max_concurrent_downloads`, `[logging]`
  (`level`, `enabled`, `max_bytes`, `backup_count`), `[hooks]` (`commands`,
  `webhook_url`, `timeout`, `retries`), `[daemon].socket`, and `YOINK_*`
  environment aliases for all settings (`YOINK_*` wins over legacy `YOINKTUI_*`).
- **Logging & diagnostics**: rotating redacted logs under
  `<data>/logs/yoink.log*`, `--verbose`, `--no-log`, `DEBUG=yoink`, expanded
  `yoink --doctor` / `yoinktui --doctor` (versions, paths, logging, daemon
  status, cookie-source presence only, terminal hints, redacted last error), and
  redacted mode-0600 `--support-bundle [PATH]` archives (config/doctor/queue/
  history/environment/last error/logs with manifest, bounded size, no network).
- **Completion hooks**: opt-in argv-template command hooks (no shell) and JSON
  webhook POSTs after state/history save, with strict placeholders
  (`{event}`, `{id}`, `{url}`, `{title}`, `{path}`, `{error}`, `{reason}`,
  `{status}`, `{uploader}`), `YOINK_HOOK_*`/`YOINK_ITEM_*` env variables,
  timeout/retries, redacted failure logs, and failure isolation; disabled by
  default. Contract: `docs/contracts/hooks.md`.
- **Cross-platform process control** (`yoink_engine/process.py`): POSIX process
  groups (`SIGSTOP`/`SIGCONT`/`SIGTERM` + kill escalation) with child cleanup;
  Windows `CREATE_NEW_PROCESS_GROUP`/`CREATE_NO_WINDOW`, UTF-8 child env,
  Toolhelp32 process-tree enumeration, native `NtSuspendProcess`/
  `NtResumeProcess` when available, `taskkill /T /F` escalation, and a
  `capabilities.pause_resume` flag with `unsupported` pause errors when native
  suspension is unavailable.
- **Coexistence/locking**: `StoreLock` at `<data>/engine.lock` (mode 0600)
  prevents concurrent writes between the engine and legacy `yoinktui` until the
  v1.2 TUI migration.
- **Docs/contracts/ADRs**: ADR 0002 (local engine + multiple clients, no public
  server by default), ADR 0003 (engine-first product split/naming), local
  protocol, diagnostics/redaction, and hooks contracts; module 13/14 plans plus
  v1.1/v1.2/v2.0 release plans.
- **Tests/CI/packaging**: `tests/engine/` suites (protocol, IPC, daemon/SDK,
  service/queue/concurrency/recovery, hooks, diagnostics/redaction, engine CLI,
  compatibility/security/import boundaries, Windows named-pipe helpers), POSIX
  cancel-while-paused and process-group cleanup tests, Windows `windows-latest`
  CI job, coverage tooling and gates (overall ≥ 60%, engine ≥ 80%), and
  dual-wheel workspace build/install verification (`uv build --all-packages`)
  with combined and engine-only fresh-venv checks (the engine wheel installs
  and imports without Textual or `yoinktui`), and tag/version validation in
  the tag-triggered release workflow.

### Changed

- Extracted `config`, `presets`, `queue`, `library`, `errors`, `models`, and
  `ytdlp` into `yoink_engine`; `yoinktui.backend.*` modules are compatibility
  shims re-exporting the engine modules.
- Root project now depends on workspace `yoink-engine` and exposes `yoink` and
  `yoinkd` scripts alongside `yoinktui`; CI and release workflows build both
  workspace packages and verify both wheels.
- `mypy` covers `src packages/engine/src`; pyproject adds coverage configuration.
- Legacy `yoinktui` TUI/headless CLI keep their existing v1 behavior and data
  paths in v1.1; full in-process engine adoption remains v1.2.
- README, module plans, release checklist, and roadmap updated for the engine
  architecture, config keys/env aliases, hooks, diagnostics, Windows notes, and
  workspace development workflow.

## [1.0.1] — 2026-11-09

### Added

- `[ui].image_mode` / `YOINKTUI_IMAGE_MODE` to choose `auto`, `kitty`, `sixel`,
  or `halfcell` thumbnail rendering.

### Fixed

- Thumbnails and the brand logo now fall back to colored half-block rendering
  on Konsole and VTE-based terminals (GNOME Terminal, MATE, Xfce) instead of
  trusting their kitty-graphics capability reply, which left the image area
  blank.

## [1.0.0] — "Product" — 2026-11-04

First official stable release of YoinkTUI! Adds full headless CLI automation, accessibility & help overlays, high-contrast theming, TLS impersonation, and automated GitHub Actions release publishing.

### Added

- **Headless CLI Mode**:
  - Run non-interactive downloads directly with `yoinktui <URL>`.
  - Machine-readable NDJSON streaming progress output via `--json`.
  - Script-friendly quiet mode via `-q` / `--quiet`.
  - Dry-run validation via `--dry-run` and yt-dlp argument inspection via `--print-command`.
  - Batch URL processing from files or standard input using `--batch-file FILE` or `--batch-file -`.
  - Headless playlist extraction and download with `--yes-playlist` and index selection via `--playlist-items` (e.g. `1,3,5-8`).
  - Command-line policy overrides: `-o/--output-dir`, `-f/--format`, `-m/--mode`, `--preset`, and `--output-template`.
  - Deterministic exit codes: `0` (success), `10` (generic error), `11` (network/connectivity), `12` (auth/403), `13` (not found/404), `14` (geo restriction), `15` (unsupported URL/extractor), `16` (ffmpeg/muxing error), `17` (disk space/permissions), `130` (cancelled/SIGINT).
- **Accessibility & Theming**:
  - High-contrast theme (`yoink-high-contrast`) featuring true `#000000` background and high-visibility tokens.
  - Interactive Help Modal (`?` or `F1`): on-demand keyboard reference table overlay.
  - Comprehensive keyboard contract documentation (`docs/contracts/keys.md`).
- **Network & Impersonation**:
  - TLS client impersonation support via `--impersonate BROWSER` (e.g. `--impersonate chrome` via `curl_cffi`) and config setting `[network].impersonate`.
  - Enhanced HTTP 403 error guidance recommending `--cookies FILE`, `--cookies-from-browser BROWSER`, or `--impersonate chrome`.
- **Release Automation**:
  - Tag-triggered GitHub Actions release workflow (`.github/workflows/release.yml`) for PyPI Trusted Publishing and GitHub Release generation.
  - Vulnerability reporting policy in `SECURITY.md`.

## [0.3.0] — "Power user" — 2026-11-03

Phase 2 "power user" work. This version is an internal development milestone;
the first public release remains v1.0.0.

### Added

- Persistent, sequential download queue (`backend/queue.py`) with item
  statuses, per-item policy snapshots, atomic JSON persistence, and automatic
  interrupted-state recovery after a restart.
- `QueueScreen` for reviewing, retrying, removing, starting, and multi-selecting
  queued items; `DownloadScreen` now renders a multi-item dashboard with per-item
  status and the current item's stream progress.
- Playlist expansion via a fast `--flat-playlist` probe and `PlaylistScreen`
  for queueing every entry.
- Playlist queue modes: Video+Audio, Video Only, and Audio Only. “Queue all”
  applies the selected mode to every playlist entry.
- Multi-select for queue and playlist rows: `Space` / `Enter` toggles a row,
  `Ctrl+A` selects all rows, and `Ctrl+Shift+A` clears the selection. Queue
  actions (`Remove selected`, `Start selected`) and playlist actions
  (`Queue selected`) run against the selection. The format picker remains
  single-select because one format maps to one download.
- Playlist quality selector with Best available and 2160p–240p caps; the chosen
  cap is applied to every entry queued from the playlist.
- `QueueScreen` “Remove all” action with a confirmation dialog for clearing
  large queues in one step.
- `--cookies FILE` and `[network].cookies_file` for Netscape `cookies.txt`
  exports, kept separate from `--cookies-from-browser`.
- `YOINKTUI_COOKIES_FILE` environment override.
- Stale-yt-dlp startup warning based on release age, not just a hard minimum.
- Udemy workflow guide covering cookie export, browser impersonation, legacy
  lecture URLs, whole-course playlist queueing, audio-only mode, and DRM
  limitations.
- SQLite download history (`backend/library.py`) with WAL mode, searchable
  records, status/size/path metadata, and interrupted-run recovery.
- `LibraryScreen` with search, details, open file/folder, copy URL, re-download,
  and delete actions.
- Built-in `music`, `archive`, and `mobile` presets plus user-defined
  `[presets.<name>]` tables; `PresetModal` applies a preset from the format
  screen and the action bar shows the active profile.
- `--continue` for resumable `.part` downloads, queue resume on startup, and
  history records for running, completed, failed, cancelled, and interrupted
  downloads.
- Snapshot coverage for every screen: URL, format, download, multi-item
  download, queue, library, playlist, preset modal, clip modal, startup error,
  and error modal, across two themes and two terminal sizes.
- Backend tests for queue serialization, resume, history, presets, and playlist
  probing.

### Changed

- `AppState` now owns the persistent `DownloadQueue`; the app owns the history
  store and queue store.
- `DownloadScreen` processes a list of queue items sequentially and continues
  after an individual item fails.
- Config serialization includes the preset tables so `--print-config` and
  `--write-default-config` document the full effective policy.
- `UrlScreen` exposes Playlist, Queue, and Library entry points.
- Data and history live under `$XDG_DATA_HOME/yoinktui/`; the queue survives a
  restart and offers to resume pending, interrupted, or failed items.

### Fixed

- A cookies file path in `cookies_from_browser` (or an unknown browser name)
  is now detected and ignored, with a warning, instead of being passed to
  yt-dlp and breaking every probe/download with "unsupported browser".
- Interrupted app exits leave queued items resumable and record the active
  download as `interrupted` in history instead of losing it.
- Queue failures are reported per item without aborting the remaining items.
- Video+Audio downloads now append the best audio stream when the selected
  format is video-only, instead of saving a silent video.
- Queue and download actions now use the highlighted format row, so clicking a
  format such as 360p before queueing no longer falls back to the initial
  best-quality default.
- Header and Footer now render on the main screens; their borders previously
  consumed their entire one-row height.
- User-controlled titles and URLs render literally, including uppercase
  bracket tags such as `[Official Video]`, instead of being parsed as markup.
- The clip modal no longer overlaps the precise-cut switch at 100×30, and the
  library table fits without a horizontal scrollbar.

## [0.2.0] — "Trustworthy" — 2026-10-23

Phase 0/1 reliability release. All P0 work for modules 01, 02, 03, 07, 10,
and 11 is in place.

### Added

- `config.toml` support at `$XDG_CONFIG_HOME/yoinktui/config.toml` with
  validated `[general]`, `[download]`, `[network]`, and `[ui]` sections.
- Configuration precedence: CLI flags > `YOINKTUI_*` environment variables >
  config file > built-in defaults.
- CLI flags `--config`, `--print-config`, `--write-default-config`,
  `--doctor`, `--quality-cap`, `--container`, `--audio-format`,
  `--audio-quality`, `--concurrent-fragments`, `--rate-limit`,
  `--default-mode`, `--theme`, `--ascii`, and `--no-color`.
- `yoinktui --doctor` pre-flight report for yt-dlp/ffmpeg, config, and
  download-directory writability.
- Typed backend errors (`DownloadError` + `ErrorReason`) with hints and
  suggested actions for network, geo, auth, not-found, disk, ffmpeg, and
  unsupported-site failures.
- Startup dependency check: missing yt-dlp/ffmpeg shows a friendly screen
  instead of a traceback.
- Probe cancellation/timeout support and a cancellable `probe()` API.
- Download stall detection, process-group cleanup, and bounded retries with
  backoff for transient network failures.
- Container fallback from mkv to mp4 for mp4/aac streams, documented in
  `docs/contracts/selection.md`.
- Per-instance `AppState`, URL validation, duplicate-submit guards, inline
  probe errors, and last-URL persistence across launches.
- Test suite (153 unit/parser/config/error/control/CLI/packaging/TUI tests,
  including 24 SVG snapshots across two themes and two terminal sizes) plus
  GitHub Actions CI on Linux and macOS and a wheel-install packaging job.
- Package metadata: single-source version via `importlib.metadata`,
  classifiers, keywords, license, changelog, and project URLs.

### Changed

- Download policy is now data: quality cap, container, audio format/quality,
  fragment concurrency, rate limit, subtitles, metadata, thumbnail, and
  keep-original options come from config/CLI instead of hardcoded constants.
- yt-dlp commands now pass `--no-config-locations` and `--no-exec`.
- Sizes and speeds consistently use binary units (KiB/MiB/GiB).
- `UrlScreen` shows inline errors and disables the input while probing instead
  of stacking error modals.
- The README documents the real backend/TUI architecture and config workflow.

### Fixed

- No orphaned yt-dlp/ffmpeg processes after cancel/quitting.
- Numeric metadata coercion for `"NA"`, `null`, zero, and non-finite values.
- `upload_date`/`duration` rendered as human labels in the info panel.

## [0.1.0] — 2026-10

### Added

- Initial TUI: URL entry, format picker, download dashboard, and completion
  flow.
- Steam-style dashboard with per-stream queue, speed/ETA/peak/disk tiles,
  overall progress, and activity log.
- Real POSIX pause/resume/cancel via process groups.
- Clip downloads with start/end ranges and precise cuts.
- Thumbnail rendering through `textual-image`.
- Cookies, proxy, and extra yt-dlp argument passthrough.

[Unreleased]: https://github.com/Zakariya-Zahid/YoinkTUI/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/Zakariya-Zahid/YoinkTUI/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/Zakariya-Zahid/YoinkTUI/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/Zakariya-Zahid/YoinkTUI/compare/v0.3.0...v1.0.0
[0.3.0]: https://github.com/Zakariya-Zahid/YoinkTUI/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Zakariya-Zahid/YoinkTUI/compare/v0.1.0...v0.2.0
