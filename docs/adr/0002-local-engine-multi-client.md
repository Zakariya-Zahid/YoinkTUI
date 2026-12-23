# ADR 0002 — Local engine service with multiple clients

- **Status:** accepted (2026-12-16)
- **Date:** 2026-12-16
- **Context:** v1.0.0 ships a TUI and headless CLI that each orchestrate
  downloads their own way. A future desktop GUI needs queue, progress,
  cancellation, and history without duplicating that logic. A network-facing
  web port would introduce a much larger security and operations surface than a
  local downloader needs.

## Decision

Extract a reusable, local-only engine and make clients thin:

1. **`EngineService` owns execution.** Queue state, worker lifecycle, history
   writes, progress/events, cancellation, concurrency, and completion hooks live
   in the backend service. `backend/` must not import Textual.
2. **TUI, CLI, and future GUI are clients.** They call the shared
   service/client interface instead of running `download()` loops in screens or
   CLI helpers. The v1 terminal app remains a separate, behavior-frozen product
   in v1.1 (with an optional adapter) and migrates to the engine in-process in
   v1.2; legacy headless `yoinktui <URL>` remains available.
3. **The daemon is local-only by default.** `yoink serve` (with an optional
   `yoinkd` alias) exposes a versioned NDJSON protocol over a Unix domain socket
   (Linux/macOS) or a user-scoped named pipe (Windows). Socket/pipe permissions
   are user-only, and there is **no TCP listener** in v1.1.
4. **No public server by default.** Future GUI clients attach to the local
   daemon or a bundled local sidecar. Any self-hosted/remote mode requires a new
   ADR covering auth, TLS via reverse proxy, quotas, sandboxing, and output-path
   restrictions; it is never enabled merely by binding a port.
5. **The RPC surface is narrow and validated.** It accepts structured commands
   (`probe`, enqueue, queue/history queries, pause/resume/cancel/retry/remove)
   and rejects raw `--yt-dlp-arg`, arbitrary cookie paths, and output paths
   outside the daemon's configured policy.

## Why not a public web port now?

A downloader server accepts arbitrary URLs and launches yt-dlp/ffmpeg. Exposed
to a network, that creates SSRF (including internal/cloud-metadata addresses),
command/argument injection through yt-dlp options, cookie/proxy credential
exfiltration, disk exhaustion, and abuse/legal exposure. Making it safe needs
authentication, authorization, TLS, container/seccomp isolation, quotas,
rate-limits, and monitoring — a different product from the local-first TUI.

If remote access becomes a real requirement, the first acceptable form is a
single-user, self-hosted local/LAN mode with explicit opt-in and a dedicated
security review, not a publicly reachable port.

## Why not keep orchestration in the TUI/CLI?

The current duplicated loops already risk TUI/CLI drift in history writes,
retries, cancellation, and event semantics. A GUI or automation client would
add a third copy. Centralizing in `EngineService` makes behavior testable once
and keeps yt-dlp as the single source of truth.

## Consequences

- The engine becomes a standalone product; the TUI migrates to an
  event/command client in v1.2 with no visible UX change, and future GUI
  clients use the same local API.
- A local protocol contract and integration tests become part of the public
  engineering surface.
- Future GUI development can be a separate client package without forking
  download logic.
- See ADR 0003 for the product split, naming, package layout, and phased
  adoption plan.
- Cross-platform process control and IPC (Unix socket + Windows named pipe)
  become v1.1 requirements.
- Local trust still matters: any process running as the user can connect to the
  daemon. The daemon must still validate messages and never expose raw command
  execution; peer-credential checks and user-only permissions reduce exposure.

## Alternatives considered

- **Public web UI/server first:** rejected for v1.1 due to security, abuse, and
  operational scope; revisit only with a separate ADR and explicit self-hosted
  requirements.
- **In-process GUI importing Python backend:** viable for a Python GUI, but
  couples UI runtime/packaging to Python and still permits only one client; the
  local daemon keeps clients independent and testable.
- **Shelling out to `yoinktui --json` from a GUI:** one-shot streams cannot
  control pause/cancel/retry or share the queue; rejected as the primary
  integration path.
