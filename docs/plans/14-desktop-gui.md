# Module 14 — Yoink Desktop (GUI client)

> Status: ⚪ planned (v2.0) · Phase: 6 · Primary files: *(new)*
> `packages/desktop/` (Tauri shell + shared web frontend);
> `docs/adr/0002-local-engine-multi-client.md`,
> `docs/adr/0003-engine-first-product-split.md`,
> `docs/contracts/local-protocol.md`

## 1. Purpose

Own the **cross-platform desktop application for non-technical users**: a thin
GUI client over the Yoink engine. It makes engine capabilities approachable
(onboarding, format choice, cookie import, queue management, notifications,
tray/background operation) without duplicating download, queue, history, or
process-control logic.

## 2. Current state

- No GUI exists. v1.0 ships the terminal app (`yoinktui`); v1.1 adds the
  standalone engine, daemon, CLI, and Python client SDK; v1.2 migrates the TUI
  to the engine and packages a sidecar engine executable.
- ADR 0002 and ADR 0003 decide: local engine + multiple clients, no public
  server by default, GUI is a future client.

## 3. Goals

- A polished, installable desktop app on Linux, macOS, and Windows that requires
  no terminal or Python knowledge.
- All download execution, queue state, history, and control stay in the engine.
- Local-only engine communication (Unix socket / Windows named pipe or
  GUI-managed sidecar); no network listener by default.
- Clear onboarding covering `yt-dlp`/`ffmpeg` availability, output folder,
  quality/presets, cookies, and HTTPS protections.
- Reliable sidecar lifecycle: start, health/version handshake, reconnect,
  clean shutdown, single-instance behavior, crash recovery.
- Safe defaults and transparent diagnostics/support bundles.

**Non-goals:** hosted/web service, remote access, multi-user server, media
player, downloading DRM-protected content, or duplicating engine logic in the
frontend.

## 4. Workstreams

### WS 14.1 — UX & client contract — **[P0]**
- [ ] Define the desktop user journeys: first-run onboarding, URL paste/drag,
      probe → format/preset selection, queue/dashboard, history/library, clips,
      settings, diagnostics, updates.
- [ ] Map every screen/action to engine client SDK/protocol commands and events;
      no local download/queue logic in the frontend.
- [ ] Choose frontend stack for the shared web UI and document
      accessibility/keyboard/theme requirements.
- [ ] Define sidecar lifecycle contract: bundled executable version, spawn/
      attach rules, handshake/capabilities, reconnect, shutdown, crash recovery.
- [ ] Define data/config path behavior and migration from v1/v1.2 where
      applicable.

### WS 14.2 — Tauri shell & frontend — **[P0]**
- [ ] Create the Tauri application shell in `packages/desktop/` and wire IPC
      bridge/engine client communication.
- [ ] Build the main screens: onboarding, URL input, format picker, downloads,
      queue, history/library, settings, diagnostics/support bundle.
- [ ] Handle URL paste/drag-drop, images/thumbnails, keyboard accessibility,
      theming/high contrast, and all error states from the engine taxonomy.
- [ ] Implement progress/event streaming with connection loss/reconnect and
      queue/history snapshot resync.
- [ ] Add frontend/shell automated tests and reusable UI contract tests.

### WS 14.3 — Engine sidecar integration — **[P0]**
- [ ] Bundle/launch the v1.2 standalone engine sidecar; detect an existing
      local engine or spawn a private one per policy.
- [ ] Implement health/version/capability checks at startup, protocol mismatch
      handling, and clean shutdown on GUI exit.
- [ ] Enforce single-instance locks and avoid duplicate engine writers.
- [ ] Add crash/restart recovery and diagnostics surfacing (logs, support
      bundle export).
- [ ] Test with mock engine and real sidecar on Linux/macOS/Windows.

### WS 14.4 — Onboarding & settings — **[P1]**
- [ ] First-run flow: dependency detection/installation guidance, output
      directory selection, quality/preset defaults, optional cookie import
      (file/browser) with privacy explanation.
- [ ] Settings UI backed by engine config with validation and safe defaults;
      concurrency, hooks, logging, clipboard/notification controls.
- [ ] Explain network/security behavior (local-only, no server) and cookie/
      credential handling.
- [ ] Support "check for updates" for GUI and engine/yt-dlp guidance.

### WS 14.5 — OS integration — **[P1]**
- [ ] Native notifications on completion/failure (reuse engine hooks;
      avoid duplicate notifications if hook + GUI both notify).
- [ ] Optional clipboard watch (opt-in, confirmation, privacy-respecting).
- [ ] Tray/background operation and close/minimize-to-tray behavior.
- [ ] Open file/folder, reveal in file manager, OS file associations where
      appropriate.
- [ ] Single-instance behavior, deep links/URL handoff where feasible.

### WS 14.6 — Packaging, signing & updates — **[P0]**
- [ ] Build platform installers/bundles (e.g., AppImage/deb/rpm or equivalent,
      macOS `.dmg`/app bundle, Windows installer) with the engine sidecar.
- [ ] Code signing/notarization, checksums, release artifacts, and reproducible
      build pipeline (module 11 WS 11.8).
- [ ] Auto-update mechanism with signed manifests and rollback/failure
      handling; document offline install.
- [ ] Clean-machine install/upgrade/uninstall tests, including path/Unicode and
      non-admin-user behavior.
- [ ] Document `yt-dlp`/`ffmpeg` dependency strategy (bundled vs. managed vs.
      guided install) and licensing.

### WS 14.7 — Security, diagnostics & quality — **[P0]**
- [ ] Threat-model the desktop app: local IPC trust, sidecar spawn/attach,
      strict message validation, no raw yt-dlp args/arbitrary paths, cookie
      protection, update channel integrity, no telemetry by default.
- [ ] Ensure support bundle/log access works without leaking secrets; expose
      logs and engine status in UI.
- [ ] Add CI jobs for desktop build/lint/tests and sidecar integration; test
      upgrade compatibility and engine protocol contracts.
- [ ] Accessibility/UX QA and snapshot/smoke coverage for main screens.

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M0 — Contracts | WS 14.1 | UX journeys, sidecar lifecycle, client mapping, and stack chosen |
| M1 — Vertical slice | WS 14.2–14.3 | GUI probes a URL, downloads via engine sidecar, shows progress, cancels |
| M2 — Core UX | WS 14.2–14.4 | Queue, history/library, clips, settings, onboarding, diagnostics usable |
| M3 — OS integration | WS 14.5 | Notifications, clipboard watch, tray/background, open-file/folder work |
| M4 — Packaging | WS 14.6 | Installers with bundled sidecar on Linux/macOS/Windows; signed/notarized; update path |
| M5 — v2.0 release | WS 14.7 + v2.0 QA | Security/QA gate green; v2.0.0 tagged/published |

## 6. Acceptance criteria

- A non-technical user can install and complete a download without a terminal,
  Python, or manual config.
- GUI contains no download/queue/history/process-control implementation; it
  exclusively uses engine client SDK/protocol.
- Engine sidecar starts reliably (or attaches to an approved instance), reports
  capabilities/version, survives/reports failures, and shuts down cleanly with
  no orphan processes.
- No TCP listener or public network surface is opened by the GUI or sidecar.
- Installers work on supported Linux, macOS, and Windows versions; updates are
  signed/verified and documented.
- Credentials/cookies/secrets never appear in UI logs or support bundles.
- Auto-generated support bundle and diagnostics are reachable from the app.

## 7. Dependencies

- v1.1 engine service/daemon/CLI/SDK (module 13), diagnostics (12), process
  control (01), config (07), CLI hooks (09), local protocol contract.
- v1.2 TUI migration (03/05/08), sidecar packaging (11 WS 11.7), API hardening
  (13).
- Module 11 distribution/signing/updates (WS 11.8); module 10 CI coverage.

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Sidecar bundling bloat/licenses/antivirus flags | Evaluate bundler early; document dependency/FFmpeg/yt-dlp licensing; sign artifacts; test clean VMs |
| GUI duplicates engine logic | Contract tests enforce client-only calls; engine owns state/events |
| Protocol drift/version mismatch | Handshake/capabilities, additive protocol v1 compatibility, bundled engine version matrix |
| Credential/cookie leaks | Never log secrets; redaction contract; UI explains local handling; support-bundle tests |
| Tray/background confuses users | Clear settings, explicit close behavior, single-instance UX |
| Update/supply-chain compromise | Signed manifests/artifacts, notarization, checksum verification, staged rollout |
| Scope creep into hosted/web mode | ADR 0002 non-goal; local-only by default; separate ADR for remote mode |
| Cross-platform UI differences | CI build/test on all OSes; accessibility/manual QA matrix |

## 9. Metrics

- Time-to-first-download for a new desktop user (target < 60 s after install).
- Install/update success rate; crash-free sessions; sidecar startup success rate.
- Support-bundle redaction test pass; zero orphan processes on exit/crash.
- Accessibility/keyboard coverage; CI duration and desktop smoke pass rate.

## 10. Open questions

- Frontend framework/state management for the shared web UI (Tauri + React/
  Svelte/Solid/etc.)?
- Should the GUI always spawn its own private engine sidecar, or prefer a
  running user daemon (`yoink serve`) when present?
- Which update channel framework (Tauri updater vs. OS package managers)?
- How should `yt-dlp`/`ffmpeg` be installed/updated for non-technical users?
- Tray-first vs. window-first behavior on startup/close per OS?
