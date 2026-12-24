# Module 01 — Download Engine

> Status: 🟢 v1.0 stable; v1.1 process-control boundary implemented and
> CI-verified · Phase: 1/6 · Primary files:
> `packages/engine/src/yoink_engine/ytdlp.py`, `process.py`
> (`src/yoinktui/backend/ytdlp.py` is a compatibility shim)
>
> Remaining unchecked items are P2 polish (chapters, SponsorBlock,
> post-download verification, optional postprocessing heartbeat). WS 01.6
> cross-platform process control is implemented and covered by POSIX tests,
> helper-process tests, and the Windows CI job; Windows runtime QA remains part
> of the v1.1 release gate.

## 1. Purpose

Own everything about **running a download**: building the `yt-dlp` command,
selecting formats, streaming progress events, pause/resume/cancel, post-processing,
and mapping failures to typed errors. This is the module that must be usable
without any TUI.

## 2. Current state

- `download()` is a generator streaming typed `ProgressEvent`s.
- `--progress-template` emits `DL|status|downloaded|total|total_estimate|speed|eta`
  plus `PP|…` and `FINAL|…` lines; the field order is frozen in
  `docs/contracts/progress.md`.
- `DownloadControl` delegates process control to `yoink_engine.process`:
  POSIX pause/resume/cancel use `SIGSTOP`/`SIGCONT`/`SIGTERM` on the process
  group (`start_new_session=True`) with kill escalation; cancel also reaches
  child processes.
- Windows launches children in a new process group with `CREATE_NO_WINDOW` and
  UTF-8 child environment settings, discovers process trees via Toolhelp32,
  pauses/resumes with `NtSuspendProcess`/`NtResumeProcess` when available, and
  terminates trees with `taskkill /T /F` escalation. `supports_pause_resume()`
  reports native suspension availability; when unavailable clients see an
  `unsupported` pause error instead of a silent fake pause (no automatic
  stop/`--continue` fallback in v1.1).
- No `signal`/`killpg`/Windows API checks leak into screens, CLI, or
  `EngineService`; `ytdlp.py` uses only the platform boundary.
- Format helpers `video_selector()` / `audio_selector()` build `-f` expressions;
  `resolve_merge_format()` falls back from mkv to mp4 for mp4/aac streams
  (documented in `docs/contracts/selection.md`).
- `Section` + `parse_timecode()` support clip downloads via
  `--download-sections` and optional `--force-keyframes-at-cuts`.
- Section downloads use a file-size progress fallback because yt-dlp's
  range downloader does not emit normal live progress hooks.
- `check_dependencies()` runs at app startup and via `yoinktui --doctor`;
  missing tools open `StartupErrorScreen` instead of a traceback.
- Commands add `--ignore-config`, `--no-config-locations`, `--no-exec`, kill the
  process group on cancel, detect stalls, and retry transient failures.
- All policy (cap, container, audio codec, fragments, rate limit, subtitles,
  metadata/thumbnail embedding, keep-original) is config-driven (module 07).
- Failures are typed (`DownloadError` + `ErrorReason`) with hints/actions.
- Sizes/speeds use binary units (KiB/MiB/GiB) everywhere.
- Site-specific workflow notes live in `docs/guides/udemy.md` (cookies,
  browser impersonation, legacy lecture URLs, and DRM limits).

## 3. Goals

- A dependable, headless, cancellable download engine with typed errors.
- All download policy (container, codec, cap, retries, concurrency) is data.
- Deterministic, testable progress parsing.

**Non-goals:** extraction/metadata (module 02), presentation (modules 03–05).

## 4. Workstreams

### WS 01.1 — Process lifecycle & robustness — **[P0]**
- [x] Add startup dependency check (`yt-dlp`, `ffmpeg`) using `tool_available`,
      surfaced as a friendly pre-flight error before any screen opens.
- [x] Capture and expose yt-dlp/ffmpeg **versions**; warn when yt-dlp is old.
- [x] Guarantee no orphan processes: terminate the whole group in `finally`.
- [x] Add `--no-exec` and `--no-config-locations` to the command for
      safety/reproducibility. (`--no-call-home` no longer exists upstream.)
- [x] Timeouts: overall stall detection (no output for N seconds → error).
- [x] Retries with backoff for transient network failures.

### WS 01.2 — Selection policy as data — **[P0]**
- [x] Replace hardcoded `1080` cap with `AppConfig.quality_cap` (module 07).
- [x] Replace hardcoded `merge_format="mkv"` / `audio_format="mp3"` with config.
- [x] Add container preference fallback (`mkv` → `mp4` when streams are mp4/aac).
- [x] Expose fragment concurrency / rate limit (`--concurrent-fragments`,
      `--limit-rate`) as options.
- [x] Keep the progressive fallback chain (`bv*+ba/b`) and document it
      (`docs/contracts/selection.md`).

### WS 01.3 — Progress contract — **[P0]**
- [x] Freeze the progress template as a documented **contract**
      (`docs/contracts/progress.md`) with field order + example lines.
- [x] Add parser tests for every field combination (module 10).
- [x] Keep decimal vs binary size formatting consistent across the app (binary).
- [x] Handle `downloaded == 0` / `total == 0` / `speed == NA` gracefully.
- [ ] Optional: emit a heartbeat when yt-dlp is silent (postprocessing).

### WS 01.4 — Failure taxonomy — **[P1]**
- [x] Introduce a `DownloadError` enum (`NETWORK`, `GEO`, `AUTH`, `NOT_FOUND`,
      `DISK`, `FFMPEG_MISSING`, `CANCELLED`, `UNKNOWN`) derived from stderr.
- [x] Each reason carries a `hint` and a suggested `action` (retry / login / …).
- [x] Replace bare `BackendError(str)` raised sites with typed errors.

### WS 01.5 — Extended capabilities — **[P2]**
- [x] Resume interrupted downloads (`--continue` / `.part` handling) + the
      queue screen's resume affordance.
- [x] Subtitles (`--write-subs`), metadata embed, thumbnail embed.
- [ ] Chapters and SponsorBlock.
- [x] Cookies file / cookies-from-browser, proxy, and playlist opt-in (`--yes-playlist`).
- [ ] Post-download verification (checksum/ffprobe) as an optional step.

### WS 01.6 — Cross-platform process control (v1.1) — **[P0]**
- [x] Put POSIX and Windows process control behind one platform boundary
      (`yoink_engine/process.py`); no `signal`/`killpg` checks leak into
      screens, CLI, or `EngineService`.
- [x] Windows: launch a contained process group/tree (`CREATE_NEW_PROCESS_GROUP`,
      `CREATE_NO_WINDOW`) and terminate the whole tree on cancel/shutdown via
      Toolhelp32 enumeration + `taskkill /T /F` escalation so `yt-dlp` and
      `ffmpeg` children cannot be orphaned.
- [x] Windows pause/resume: use native `NtSuspendProcess`/`NtResumeProcess`
      suspension where available; advertise `capabilities.pause_resume=false`
      and return an `unsupported` error when unavailable instead of pretending
      to pause (resolved M0 decision; no automatic stop/`--continue` fallback in
      v1.1).
- [x] Handle Windows console encoding (`UTF-8`/`PYTHONUTF8`) and no-window
      creation flags; test path quoting/spaces and Unicode paths.
- [x] Add POSIX regression coverage for cancel-while-paused and process-group
      cleanup plus helper-process tests; add Windows helper-process and
      named-pipe tests to the Windows CI job (module 10).
- [x] Document platform behavior and limitations in README and module 11 notes.

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M1 — Safe pre-flight | WS 01.1 startup checks | Missing deps produce a clear modal, never a traceback |
| M2 — Config-driven | WS 01.2 | No hardcoded cap/container/codec in code paths |
| M3 — Contract-tested | WS 01.3 | Parser tests cover 100% fields; CI enforces |
| M4 — Typed errors | WS 01.4 | UI shows reason + suggested action for every failure |
| M5 — Cross-platform (v1.1) | WS 01.6 | Pause/resume/cancel and tree cleanup work on Linux, macOS, and Windows (implemented; POSIX tests, helper-process coverage, and Windows CI green; Windows runtime QA remains in the v1.1 release gate) |

## 6. Acceptance criteria

- `download()` never leaves a zombie process, even on cancel while paused.
- On Windows, cancelling a download terminates the whole yt-dlp/ffmpeg process
  tree; pause/resume follows the documented platform strategy.
- Killing the app mid-download stops yt-dlp and ffmpeg.
- Speed/ETA shown by the UI match yt-dlp's own output within ±10%.
- The engine can be driven from a plain Python script with no Textual import.

## 7. Dependencies

- Module 07 (Config) for policy values.
- Module 10 (Quality) for parser/contract tests.
- Module 12 (Diagnostics) for logging + version reporting.

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| yt-dlp template field renames | Contract tests + version guard + tolerant parser |
| SIGSTOP unsupported (Windows) | Native suspension where available + `pause_resume` capability flag / `unsupported` error + Windows CI (documented v1.1 limitation) |
| ffmpeg missing mid-postprocess | Detect at pre-flight; typed `FFMPEG_MISSING` |
| Long-running stall | Heartbeat + stall timeout |

## 9. Metrics

- Download success rate; retries per download.
- Parser test coverage; count of untyped error paths (target 0).
- Orphaned-process incidents (target 0).

## 10. Open questions

- ~~How should Windows pause/resume surface in clients when native suspension
  is unavailable?~~ Resolved (v1.1): `capabilities.pause_resume=false` and an
  `unsupported` error from `item.pause`; cancel/retry remain available, and a
  stop/`--continue` restart fallback is not automatic in v1.1.
- Is `--ignore-config` right as a default, or should we layer user yt-dlp config?

Queue concurrency (N workers) is owned by `EngineService` in module 13; this
module stays per-download process control.
