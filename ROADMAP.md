# Yoink — Roadmap

> A local-first download ecosystem for YouTube and 1000+ sites built on
> `yt-dlp` + `ffmpeg`: the standalone Yoink Engine (`yoink_engine`), the
> keyboard-driven Yoink TUI (`yoinktui`), and the future Yoink Desktop GUI.

This roadmap is **modular**, not a task dump. Work is grouped into long-lived
**modules** (one document per module under [`docs/plans/`](docs/plans/)). Each
module owns a slice of the product and keeps its own workstreams, milestones,
and metrics. Modules span multiple releases; they are never "finished once".

---

## 1. Vision

Make downloading media from the terminal **fast, trustworthy, and pleasant**:

- **Trustworthy** — clear progress, correct speed/ETA, resumable, real errors.
- **Fast** — start a download in a few keystrokes; never blocks the UI.
- **Pleasant** — a polished, consistent TUI that looks intentional on every screen.

Non-goals: becoming a media *player*, a browser, a full-blown download farm, or
a publicly exposed web service. We orchestrate `yt-dlp` well and present it
beautifully. **Yoink Engine** is the primary product; Yoink TUI and the future
Yoink Desktop are separate clients. Local clients talk to a local engine; any
network-facing mode requires a separate security decision.

---

## 2. Guiding principles

1. **The engine is a product, clients are thin.** `yoink_engine` must be usable
   headlessly (TUI/CLI/daemon/GUI) with zero Textual imports; the terminal app
   and future desktop app consume it rather than owning download logic.
2. **One source of truth per concern.** Metadata lives in `models.py`, process
   control in `process.py`, engine orchestration in `service.py`, presentation
   in `tui/`.
3. **Never block the event loop.** All I/O runs in workers; the UI only renders.
4. **Fail visibly and recoverably.** Every error maps to a typed reason + action.
5. **Config over code.** Caps, containers, output paths, and presets are data.
6. **Every module is testable in isolation.**
7. **Local by default.** The engine may expose local IPC to local clients, but
   never a public network surface by default. Remote access needs its own ADR,
   auth, sandboxing, and quotas.

---

## 3. How this roadmap is organized

- **Module** — a durable area of ownership (e.g. *Download Engine*).
- **Workstream (WS)** — a themed group of tasks inside a module.
- **Priority** — `P0` (now, blocking quality), `P1` (next), `P2` (later/nice).
- **Status** — 🟢 stable · 🟡 in progress · 🔴 needs work · ⚪ not started.

Legend used inside module docs:

```
[x] done     [ ] todo     [~] in progress     [!] blocked     [-] dropped
```

**Workflow:** pick the lowest-numbered `P0` task in the module you own, do it,
tick the box, and update the module's *Current state* and the index table in
[`docs/plans/README.md`](docs/plans/README.md).

---

## 4. Phase overview

| Phase | Theme | Exit criteria |
|-------|-------|---------------|
| **Phase 0 — Foundations** | Stabilize v0.1.0 | Known bugs fixed, test harness + CI green, wheel installs cleanly |
| **Phase 1 — Reliable core** | Backend robustness | Typed errors, startup checks, config file, resume, retries |
| **Phase 2 — Power UX** | Queue, library, presets | Playlists/queue, persistent history, presets, theming |
| **Phase 3 — Automation** | CLI & headless | Flags, non-interactive mode, yt-dlp passthrough, hooks |
| **Phase 4 — Scale & polish** | Perf, a11y, distribution | Snapshot tests, a11y pass, PyPI + installers, i18n |
| **Phase 5 — Multi-client foundation** | Shared engine & local API | Standalone engine; local IPC daemon/CLI/SDK; diagnostics; Windows CI; TUI kept functional (adopted in v1.2) |
| **Phase 6 — Desktop client** | Yoink Desktop | Tauri GUI + bundled engine sidecar; installers, onboarding, OS integration, updates |

Phases overlap deliberately — modules advance independently.

---

## 5. Module index

| # | Module | Doc | Status | Phase focus |
|---|--------|-----|--------|-------------|
| 01 | Download Engine | [01-download-engine](docs/plans/01-download-engine.md) | 🟢 | 1 |
| 02 | Media Metadata & Extraction | [02-media-metadata](docs/plans/02-media-metadata.md) | 🟢 | 1 |
| 03 | TUI Shell & Navigation | [03-tui-shell](docs/plans/03-tui-shell.md) | 🟢 | 1 |
| 04 | Format Picker & Preview | [04-format-picker](docs/plans/04-format-picker.md) | 🟢 | 2 |
| 05 | Download Manager & Queue | [05-download-manager](docs/plans/05-download-manager.md) | 🟢 | 2 |
| 06 | Theming, A11y & Keybindings | [06-theming-accessibility](docs/plans/06-theming-accessibility.md) | 🟢 | 4 |
| 07 | Configuration & Profiles | [07-configuration-profiles](docs/plans/07-configuration-profiles.md) | 🟢 | 1 |
| 08 | History, Library & Persistence | [08-history-library](docs/plans/08-history-library.md) | 🟢 | 2 |
| 09 | CLI & Automation | [09-cli-automation](docs/plans/09-cli-automation.md) | 🟢 | 3 |
| 10 | Quality: Tests, CI & Types | [10-quality-testing](docs/plans/10-quality-testing.md) | 🟢 | 0 |
| 11 | Packaging, Release & Distribution | [11-packaging-release](docs/plans/11-packaging-release.md) | 🟢 | 0 |
| 12 | Performance, Resources & Diagnostics | [12-performance-diagnostics](docs/plans/12-performance-diagnostics.md) | 🟡 | 4 |
| 13 | Engine Service & Local API | [13-engine-service](docs/plans/13-engine-service.md) | 🟡 | 5 |
| 14 | Yoink Desktop (GUI client) | [14-desktop-gui](docs/plans/14-desktop-gui.md) | ⚪ | 6 |

---

## 6. Release milestones

### v0.2.0 — "Trustworthy" — ✅ implemented, unreleased internal milestone
- All `P0` tasks in modules 01, 02, 03, 07, 10, 11.
- Typed error taxonomy + startup dependency checks (yt-dlp/ffmpeg).
- Config file (`~/.config/yoinktui/config.toml`) with output dir, quality cap,
  container, audio codec.
- Test suite (unit + parser + smoke + snapshots) and CI on Linux + macOS.
- README corrected to the real architecture.

See [`CHANGELOG.md`](CHANGELOG.md) and [`docs/RELEASING.md`](docs/RELEASING.md).

### v0.3.0 — "Power user" — ✅ implemented, unreleased internal milestone
- [x] Queue / playlist support and multi-item dashboard.
- [x] Persistent history + library browse screen.
- [x] Presets (*Music*, *Archive*, *Mobile*) and resume pending, interrupted, or failed downloads.
- [x] Snapshot tests for every screen.

The first public release and tag remain v1.0.0.

### v1.0.0 — "Product" — ✅ implemented
- [x] Headless CLI mode (`yoinktui <URL>`, `-q`, `--json`, batch input `-`, `--yes-playlist`, `--playlist-items`, deterministic exit codes).
- [x] Accessibility pass (high-contrast theme, `--no-color`, ASCII mode, `?`/`F1` help overlay modal, documented keyboard contract).
- [x] TLS Impersonation (`--impersonate`) and actionable HTTP 403 guidance.
- [x] Packaging & Release automation (v1.0.0 bump, Production/Stable classifier, `.github/workflows/release.yml`, `SECURITY.md`).

### v1.1.0 — "Engine Foundation" — 🟡 release prepared (local gates/wheels verified; manual QA/tag/publish pending)
**Standalone engine, local API, and platform/diagnostics foundation before any GUI or remote surface.**

- [x] Standalone `EngineService` + local daemon/IPC (`yoink serve`/`yoinkd`,
      Unix socket / Windows named pipe, versioned NDJSON commands/events; no TCP
      listener) ([module 13](docs/plans/13-engine-service.md)).
- [x] Engine CLI (`yoink`) and Python client SDK (`yoink_engine`) with typed
      query/control methods and one-shot download; legacy `yoinktui` remains
      functional ([module 09](docs/plans/09-cli-automation.md),
      [module 13](docs/plans/13-engine-service.md)).
- [x] Structured rotating logs, `--verbose`/`--no-log`, expanded `--doctor`,
      and redacted `--support-bundle`
      ([module 12](docs/plans/12-performance-diagnostics.md)).
- [x] Cross-platform process control for pause/resume/cancel and process-tree
      cleanup; Windows CI job/tests configured
      ([module 01](docs/plans/01-download-engine.md),
      [module 10](docs/plans/10-quality-testing.md)).
- [x] Engine-owned completion hooks (notify-send, webhook, custom command),
      bounded concurrent downloads, and security/recovery tests.
- [x] TUI kept functional as a separate, behavior-frozen product with v1 data
      compatibility and single-writer lock; no early adapter landed; full
      in-process migration is v1.2.
- [x] ADR 0002 (local engine + multiple clients; no public server) and ADR 0003
      (engine-first product split/naming) accepted
      ([ADR 0002](docs/adr/0002-local-engine-multi-client.md),
      [ADR 0003](docs/adr/0003-engine-first-product-split.md)).

Release preparation is complete in the repository: both workspace packages are
versioned `1.1.0`, `uv.lock`/`CHANGELOG.md`/roadmap/`SECURITY.md`/release docs
are updated, the full local gate passes, and combined plus engine-only wheels
were verified in clean environments. Implementation CI is green on
Linux/macOS/Windows. Still open: manual QA on target platforms, then tag
`v1.1.0` and publish. See
[`docs/plans/v1.1.0-foundation.md`](docs/plans/v1.1.0-foundation.md) for scope,
milestones, exit criteria, and the manual QA matrix. GUI/web clients are
explicitly out of scope; they start after this foundation.

### v1.2.0 — "Adoption" — 📋 planned
**Adopt the engine in the terminal product and package it as a standalone sidecar.**

- [ ] TUI migrates to `EngineService` in-process with no visible UX change;
      snapshots/navigation parity and a unified queue/history writer
      ([module 03](docs/plans/03-tui-shell.md),
      [module 05](docs/plans/05-download-manager.md),
      [module 08](docs/plans/08-history-library.md)).
- [ ] Sidecar/bundled-engine packaging: self-contained engine executable per OS
      with documented Python runtime and `yt-dlp`/`ffmpeg` strategy
      ([module 11](docs/plans/11-packaging-release.md),
      [module 13](docs/plans/13-engine-service.md)).
- [ ] Engine API/protocol stabilization from real TUI/CLI/sidecar usage;
      compatibility and upgrade tests
      ([module 13](docs/plans/13-engine-service.md),
      [module 10](docs/plans/10-quality-testing.md)).
- [ ] Deferred client polish: opt-in clipboard watch, shell completions, and
      config migration ([module 09](docs/plans/09-cli-automation.md),
      [module 07](docs/plans/07-configuration-profiles.md)).

See [`docs/plans/v1.2.0-adoption.md`](docs/plans/v1.2.0-adoption.md).

### v2.0.0 — "Yoink Desktop" — 📋 planned
**Cross-platform desktop application for non-technical users.**

- [ ] Tauri + shared web frontend thin client over the engine SDK/local protocol
      ([module 14](docs/plans/14-desktop-gui.md)).
- [ ] Bundled engine sidecar with lifecycle/health/reconnect and installers for
      Linux, macOS, and Windows.
- [ ] Onboarding, cookie import, notifications, tray/background operation, and
      signed auto-updates.
- [ ] Local-only boundary preserved: no TCP listener, no public server by
      default; signed artifacts and redaction/diagnostics verified.

See [`docs/plans/v2.0.0-desktop.md`](docs/plans/v2.0.0-desktop.md).

## 7. Cross-cutting KPIs

| KPI | Target | Measured by |
|-----|--------|-------------|
| Crash-free sessions | ≥ 99.5% | Diagnostics module |
| Download success rate | ≥ 98% on supported sites | History module |
| Time-to-first-download | ≤ 15 s from launch | Manual benchmark |
| Cold start | ≤ 400 ms to first paint | Perf module |
| Speed/ETA accuracy | within ±10% of yt-dlp | Parser tests |
| Test coverage (engine / overall) | ≥ 80% engine, ≥ 60% overall | Quality module / CI gates |
| Engine orchestration paths | 1 in `yoink_engine` (v1.1); legacy TUI duplicate removed in v1.2 | Architecture/import-boundary + parity tests |
| Orphan yt-dlp/ffmpeg processes | 0 | Process-control tests |
| Support-bundle secret leaks | 0 | Redaction tests |
| Daemon network listeners | 0 (local IPC only) | Protocol/security tests |
| TUI UX regressions after engine migration | 0 snapshot/flow diffs (v1.2) | TUI snapshot + flow tests |
| Desktop clean-VM install success | ≥ 95% (v2.0) | Release QA matrix |

---

## 8. Top risks

| Risk | Impact | Mitigation |
|------|--------|------------|
| Site changes break extraction | High | Track yt-dlp releases; add `yt-dlp -U` guidance; typed errors |
| Progress template format drifts | Medium | Parser contract tests + version guard |
| Terminal graphics inconsistency | Medium | Capability detection + graceful fallbacks |
| Feature creep into a player/DL farm | Medium | Re-read vision & non-goals each planning cycle |
| Daemon becomes an unintended network surface | High | Local IPC only in v1.1; user-only permissions; no TCP; raw yt-dlp args rejected; separate ADR for remote mode |
| Engine refactor regresses TUI/CLI behavior | Medium | TUI snapshots + CLI parity tests + event contract tests; TUI v1 kept functional until v1.2 migration |
| TUI v1 and engine write the same queue/history | Medium | Single-writer/coexistence lock; migrate TUI in v1.2; storage migration tests |
| Sidecar packaging bloats or fails across OSes | High | Evaluate bundler early; CI clean-VM smoke tests; document `yt-dlp`/`ffmpeg` policy |
| Desktop app scope creep or update-channel compromise | High | Thin client + local IPC only; no TCP; signed/notarized updates; threat model; ADR 0002 non-goal |
| Windows process control differs from POSIX | Medium | Platform abstraction, documented fallback, Windows CI |
| Coverage gaps → regressions | Medium | CI gates (ruff/mypy/pytest/snapshots); coverage reporting in v1.1 |

---

## 9. Keeping this document current

- Every module doc is the **source of truth** for its area; update it in the same
  PR as the code change.
- Review the whole roadmap once per release; move `P2` → `P1` only when `P0` is clear.
- Keep the module index table's **Status** column honest.
