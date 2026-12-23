# ADR 0003 — Engine-first product split and naming

- **Status:** accepted (2026-12-16)
- **Date:** 2026-12-16
- **Context:** YoinkTUI v1.0.0 is a terminal-focused product. The long-term goal
  is a cross-platform desktop application for non-technical users, backed by a
  reusable background engine. The terminal UI should remain a stable product for
  existing users while the engine becomes the primary integration surface.

## Decision

Split the product into a small family built around one local engine:

1. **Yoink Engine is the primary product.**
   - Python package/module: `yoink_engine`.
   - Engine CLI: `yoink`; canonical daemon command `yoink serve` with an
     optional `yoinkd` convenience alias.
   - Headless, no Textual imports, owns queue, workers, history, cancellation,
     concurrency, events, hooks, logging, config, and the local protocol.
   - Usable as an embedded Python SDK, a local daemon, and a standalone
     executable sidecar for desktop clients.
2. **Yoink TUI is a separate terminal product.**
   - Existing command/package `yoinktui` stays supported and behavior-frozen in
     v1.1; its UX does not change.
   - An early in-process engine adapter is optional in v1.1.
   - Full migration to the engine in-process happens in v1.2 with no visible UX
     change and snapshot parity.
3. **Yoink Desktop is the future GUI client.**
   - Planned for v2.0; likely Tauri + shared web frontend.
   - Thin client with no download logic; talks to the local engine via IPC or a
     GUI-managed sidecar process.
   - Bundled engine sidecar and installers, onboarding, cookie import,
     notifications, tray/background operation, and updates.
4. **Monorepo with strict package boundaries.**
   - Target layout: `packages/engine/` (`yoink_engine`), `packages/tui/`
     (`yoinktui`), and later `packages/desktop/`.
   - Engine and TUI are separately buildable/publishable artifacts; the engine
     must never import Textual or TUI modules.
   - Existing v1 config/queue/history paths remain compatible for v1.1/v1.2;
     any path/brand migration is backward-compatible and documented.
5. **Phased delivery.**
   - **v1.1 — Engine Foundation:** standalone `EngineService`, local daemon/IPC,
     engine CLI/client SDK, diagnostics/logging/support bundle, Windows process
     control and CI; TUI remains functional.
   - **v1.2 — Engine Adoption & Hardening:** TUI migrates in-process with no UX
     change, sidecar/bundled-engine packaging, API stabilization from real client
     usage, client UX polish (clipboard watch, completions).
   - **v2.0 — Yoink Desktop:** cross-platform GUI, bundled sidecar installers,
     onboarding, OS integration, and updates.
6. **Local-only boundary remains.** No TCP listener, public server, or remote
   access by default. Desktop sidecars use the same local socket/pipe protocol
   and security validation as `yoink serve`.

## Why this split

- A GUI can be released without forcing a rewrite of the terminal experience,
  while the TUI can adopt the engine later without visible regressions.
- A standalone engine makes the download logic testable once and usable by
  scripts, automation, TUI, and GUI.
- Separate artifacts let non-technical desktop users get a bundled runtime while
  developer/power users can install the wheel or CLI.
- Keeping v1.0 data paths and `yoinktui` compatibility avoids breaking existing
  users during the transition.

## Consequences

- Repository/build restructuring to package boundaries is needed before or
  during v1.1; compatibility shims keep `yoinktui` working.
- The engine must expose health/version/capabilities, a stable Python client SDK,
  and a clean sidecar lifecycle for GUI use.
- Sidecar packaging must solve Python runtime, `yt-dlp`, and `ffmpeg` bundling or
  discovery on Linux, macOS, and Windows.
- Two queue/history writers during v1.1 (legacy TUI and engine) require a
  single-writer/lock strategy until the v1.2 TUI migration lands.
- The v2.0 desktop client inherits the same local security model; public
  network exposure remains a separate product decision.

## Alternatives considered

- **Keep everything inside `yoinktui`:** rejected because it couples the GUI to
  the terminal package name/runtime and keeps orchestration in the UI product.
- **Fork the engine into a separate repository immediately:** viable later, but
  a monorepo with strict boundaries reduces coordination and test duplication
  during v1.1/v1.2.
- **Build the GUI first without a daemon:** rejected; an embedded GUI backend
  would duplicate orchestration and fail to support background/automation usage.
- **Force TUI migration in v1.1:** rejected to keep the terminal product stable
  while the engine foundation, daemon, and Windows work land first.
