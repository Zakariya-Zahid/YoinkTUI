# Yoink Engine

Standalone local-first download engine for the Yoink product family.

- `yoink_engine` — embedded Python service and client SDK.
- `yoink` — engine CLI (including `yoink serve` for the local daemon).
- `yoinkd` — convenience alias for `yoink serve`.

The engine is local-only by default. The daemon communicates over a Unix domain
socket (Linux/macOS) or user-scoped named pipe (Windows) using versioned NDJSON;
it never opens a TCP listener. See `docs/contracts/local-protocol.md` in the
repository for the protocol contract.

Requires `yt-dlp` and `ffmpeg` on `PATH`.
