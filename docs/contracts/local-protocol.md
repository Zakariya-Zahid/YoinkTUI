# Local Engine Protocol (v1)

> Status: ✅ accepted (v1.1) · Protocol version **1.0** · Engine package:
> `yoink_engine` · Reference implementation:
> `packages/engine/src/yoink_engine/protocol.py`, `daemon.py`, `client.py`
>
> This contract covers the local-only NDJSON protocol between a Yoink client
> (engine CLI, Python SDK, future desktop GUI/sidecar) and the `yoink serve`
> daemon. It intentionally defines **no network transport** and no public
> server surface. A future remote/self-hosted mode requires a separate ADR with
> authentication, TLS/reverse-proxy guidance, quotas, and sandboxing.

## 1. Scope and design rules

- Transport is **local IPC only**: Unix domain sockets on Linux/macOS and
  Windows named pipes on Windows. No TCP/UDP listener is opened in v1.1.
- Messages are UTF-8 NDJSON: exactly one JSON object per line, terminated by
  `\n`. Lines may end with `\r\n`.
- Every request, response, and event carries `"v": 1` (major protocol version).
  Additive fields and compatible minor additions are allowed within v1; an
  unknown major version is rejected with `unsupported_version`.
- A client must send `hello` before any command other than `hello`.
- The daemon is started explicitly (`yoink serve`). Clients do not auto-spawn
  it in v1.1. `yoink download` (or `yoink <URL>`) attaches to a running daemon
  when the default endpoint is available, otherwise it runs an in-process
  embedded engine for that invocation.
- The RPC surface never accepts raw yt-dlp arguments, arbitrary cookie paths,
  proxies, executable paths, or output paths. Those come only from local
  configuration owned by the engine process.
- Limits are enforced on both sides: maximum line size, maximum clients,
  bounded per-client event queues, progress coalescing, idle timeout, and
  clean shutdown.

## 2. Endpoints and startup

### Default endpoints

| Platform | Default endpoint | Override |
|-----------|------------------|----------|
| Linux/macOS | `$XDG_RUNTIME_DIR/yoink/engine.sock`, else `$XDG_STATE_HOME/yoink/engine.sock`, else `~/.local/state/yoink/engine.sock` | `--socket PATH`, `[daemon].socket`, `YOINK_DAEMON_SOCKET` |
| Windows | `\\.\pipe\yoink-<user>` (user name sanitized to `[A-Za-z0-9_-]`) | `--socket NAME_OR_PIPE`, `[daemon].socket`, `YOINK_DAEMON_SOCKET` |

- On POSIX the socket is created with mode `0600`; the default parent `yoink`
  directory is tightened to `0700`. On Linux, `SO_PEERCRED` is checked when
  available and connections from another UID are closed.
- On Windows, the named pipe uses a user-only security descriptor (current
  user SID, full access) when available and a user-specific pipe name otherwise.
- A stale Unix socket left by a crashed process is removed only after a
  connect probe confirms nobody is listening. A live socket or a non-socket file
  at the path is rejected; the daemon never deletes arbitrary files.
- A single-writer advisory lock (`<data>/engine.lock`, mode `0600`) is acquired
  before service start and held for the daemon's lifetime. A second engine or a
  legacy `yoinktui` process fails with a clear locked error rather than writing
  the shared queue/history concurrently.
- **Startup / attach rules:**
  - `yoink serve [--config PATH] [--socket PATH] [--log-level LEVEL]` runs the
    daemon in the foreground and is the canonical startup command.
  - `yoinkd` is a real convenience entry point equivalent to `yoink serve`.
  - `yoink status|queue|history|probe|pause|resume|cancel|retry|remove` attach
    to an explicit or default endpoint and report `daemon_unavailable` if the
    daemon is not running. They never spawn a daemon.
  - `yoink download ...` / `yoink <URL>` attaches when a daemon is reachable
    at the endpoint; if the default endpoint has no daemon it starts an
    embedded `EngineService` for that one-shot invocation. If `--socket` is
    given explicitly, it is attach-only and does not fall back.
  - Legacy `yoinktui` v1 remains a separate product in v1.1 and does not attach
    to the daemon; its full in-process migration is v1.2.

### Operating system integration (examples)

Run the daemon under a user service manager so it owns the lock and exits
cleanly on stop/restart:

```ini
# ~/.config/systemd/user/yoink.service
[Unit]
Description=Yoink local download engine
After=network-online.target

[Service]
ExecStart=%h/.local/bin/yoink serve
Restart=on-failure
RestartSec=2
# Optional: override config/socket
# Environment=YOINK_DAEMON_SOCKET=%t/yoink/engine.sock

[Install]
WantedBy=default.target
```

```xml
<!-- ~/Library/LaunchAgents/com.yoink.engine.plist (key fields) -->
<key>Label</key><string>com.yoink.engine</string>
<key>ProgramArguments</key>
<array>
  <string>/usr/local/bin/yoink</string>
  <string>serve</string>
</array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
```

On Windows, run `yoink serve` from Task Scheduler or a user logon script, or
run `yoinkd`; the default per-user pipe name requires no configuration.

## 3. Framing and envelopes

### Request

```json
{"v":1,"id":"req-1","method":"queue.enqueue","params":{"url":"https://example.com/v","mode":"audio"}}
```

- `v` (integer, required): protocol major version, currently `1`.
- `id` (string, required): 1–128 characters; used to correlate the response.
- `method` (string, required): one of the methods in section 5.
- `params` (object, optional, default `{}`): validated strictly against the
  method's allowlist.

### Success response

```json
{"v":1,"id":"req-1","ok":true,"result":{"id":"a1b2c3d4e5f6","status":"pending"}}
```

### Error response

```json
{
  "v": 1,
  "id": "req-1",
  "ok": false,
  "error": {
    "code": "invalid_params",
    "reason": "invalid_params",
    "message": "'url' must be an http:// or https:// URL",
    "hint": "Only HTTP(S) media URLs are accepted over the protocol.",
    "action": ""
  }
}
```

`id` may be `null` when the request envelope or JSON itself could not be parsed.
`message`, `hint`, and `action` are redacted for secrets before transmission.

### Event

```json
{"v":1,"event":"progress","seq":42,"data":{"id":"a1b2c3d4e5f6","url":"https://example.com/v","title":"Example","status":"running","downloaded":1024,"total":4096,"speed":512,"eta":6,"progress":{"downloaded":1024,"total":4096,"speed":512,"eta":6,"status":"downloading"},"paused":false}}
```

- Events are only sent to sessions whose `hello` had `subscribe: true`
  (the default).
- `seq` is a monotonically increasing per-service event sequence number. Gaps
  can occur when a slow client's bounded queue coalesces/drops progress events.
- Events have no `id`; responses always have `id`.

## 4. Handshake (`hello`)

Request:

```json
{"v":1,"id":"h1","method":"hello","params":{"client_id":"my-client","subscribe":true}}
```

Response `result` (shape; additive fields allowed):

```json
{
  "protocol_version": 1,
  "protocol_minor": 0,
  "engine_version": "1.0.0",
  "server_version": "1.0.0",
  "capabilities": {
    "platform": "linux",
    "python": "3.12.4",
    "pause_resume": true,
    "max_concurrent_downloads": 1,
    "features": ["queue","history","hooks","logging","support_bundle","concurrent_downloads","snapshot_resync"],
    "limits": {
      "max_line_bytes": 1048576,
      "max_clients": 32,
      "max_outbound_events": 256,
      "max_request_id_chars": 128
    }
  },
  "daemon": {
    "pid": 1234,
    "started_at": "2026-12-16T12:00:00+00:00",
    "socket": "/run/user/1000/yoink/engine.sock",
    "event_seq": 0,
    "platform": "linux"
  },
  "client": {"id": "my-client", "subscribed": true}
}
```

- A request without `v: 1` is rejected (`invalid_request` /
  `unsupported_version`) and the connection is closed.
- Any command before `hello` returns `handshake_required`.
- The Python SDK checks `protocol_version` against its own supported major and
  closes with `unsupported_version` on mismatch.

## 5. Methods

| Method | Params (strict allowlist) | Result |
|--------|---------------------------|--------|
| `hello` | `client_id?` (string ≤128), `subscribe?` (bool, default true) | handshake object above |
| `daemon.status` | none | `hello` fields + `queue_count`, `history` stats, `shutdown_requested` |
| `snapshot` | none | `engine_version`, `protocol_version`, `started_at`, `event_seq`, `queue` (snapshots), `stats`, `active` ids |
| `probe` | `url` (required), `playlist?` (bool), `playlist_items?` (string ≤200) | normalized media object or playlist `{title, entries}` |
| `queue.enqueue` | `url` (required), `mode?` (`video`/`vonly`/`audio`), `preset?` (name ≤64), `title?` (≤500), `section?` `{start,end?,precise?}` | queue item snapshot |
| `queue.list` | none | `{"items": [queue item snapshots]}` |
| `queue.get` | `id` (required, 1–128 chars) | queue item snapshot |
| `item.pause` | `id` | updated snapshot (`paused: true` when supported) |
| `item.resume` | `id` | updated snapshot (`paused: false`) |
| `item.cancel` | `id` | updated snapshot (or removed summary if item was removed) |
| `item.retry` | `id` | updated snapshot (only failed/cancelled/interrupted items) |
| `item.remove` | `id` | `{"id": "...", "removed": true}` |
| `history.list` | `query?` (≤200 chars), `limit?` (1–1000, default 100), `offset?` (≥0), `status?` (`running`/`done`/`failed`/`cancelled`/`interrupted`) | `{"items": [...], "limit": n, "offset": n}` |
| `history.get` | `id` (positive integer) | history record |
| `history.stats` | none | `{"stats": {"total", "done", "failed", "interrupted", "bytes"}}` |
| `daemon.shutdown` | none | `{"shutting_down": true}`, then daemon stops cleanly |

### Queue item snapshot fields

`id`, `url`, `title`, `uploader`, `selector`, `out_template`, `extract_audio`,
`mode`, `section`, `expected_bytes`, `merge_format`, `audio_format`,
`audio_quality`, `concurrent_fragments`, `rate_limit`, `write_subtitles`,
`embed_metadata`, `embed_thumbnail`, `keep_original`, `status`, `error`,
`output_path`, `paused`, `progress`.

`extra_args` is deliberately never returned over the protocol (it may contain
locally configured proxy/cookie arguments). `out_template` is read-only and
generated by the engine inside the configured download directory; it is never
accepted as an input parameter.

### `section` validation

- `start`: finite number ≥ 0 (default `0`).
- `end`: finite number > `start`, or `null` (to end of media).
- `precise`: boolean (default `false`).
- Any unknown key is rejected with `invalid_params`.

## 6. Events

All item events include the item snapshot fields (including `id`, `url`,
`title`, `status`, `paused`, `progress`) plus event-specific fields:

| Event | Extra data |
|-------|------------|
| `queued` | — (emitted on enqueue/retry) |
| `started` | — |
| `progress` | `downloaded`, `total`, `speed`, `eta`; pause/resume updates include `state: "paused" \| "resumed"` and updated `paused` |
| `postprocess` | `section`, `filename` |
| `done` | `path`, `size`, `duration_s` |
| `failed` | `reason` (typed `ErrorReason` value, or `interrupted` on shutdown), `hint`, `action`; `error` message |
| `cancelled` | `removed: true` when cancellation was caused by `item.remove` |

- High-frequency `progress` events are coalesced by the daemon per client:
  when the per-client queue reaches its limit, an older progress event (same
  item first, otherwise the oldest queued progress) is dropped before any
  lifecycle event. A slow client therefore cannot stall the download worker.
- Clients that need authoritative state resync after a reconnect or event gap
  call `snapshot` and `history.list`; `EngineClient.resync()` returns
  `{"snapshot": ..., "history": ..., "stats": ...}`. `RemoteEngineClient.
  reconnect()` performs a fresh handshake and resync.

## 7. Errors and exit codes

The error object always has `code`, `reason`, `message`, `hint`, `action`.
`reason` reuses backend error reasons (`network`, `auth`, `geo`, `not_found`,
`disk`, `ffmpeg_missing`, `cancelled`, `interrupted`, `unsupported`,
`no_streams`, `unknown`) plus engine reasons:

| Reason / code | Meaning |
|---------------|---------|
| `invalid_request` | Malformed envelope, missing/invalid fields, oversized message |
| `invalid_json` | Line was not valid JSON / wrong JSON value |
| `invalid_params` | Unknown/missing/invalid params, invalid URL/section/limits |
| `forbidden` | Forbidden param key or output path outside policy |
| `method_not_found` | Unknown method |
| `handshake_required` | Command sent before `hello` |
| `unsupported_version` | Protocol major version mismatch |
| `message_too_large` | Line exceeded `MAX_LINE_BYTES` (1 MiB) |
| `daemon_unavailable` | No daemon listening at the endpoint (client-side) |
| `connection_closed` | IPC connection lost or closed |
| `timeout` | Client timeout waiting for response/item |
| `busy` | Too many concurrent clients |
| `locked` | Another engine/legacy process owns shared stores |
| `invalid_state` | Operation not valid for current item/engine state |
| `invalid_config` | Configuration invalid for engine operation |
| `internal` | Unhandled daemon error (details logged redacted) |

Engine CLI exit-code mapping (stable): `0` success, `1` general/unknown/locked,
`2` usage/validation/protocol request errors, `3` daemon unavailable/busy/
connection closed, `4` handshake/protocol version errors, `10` network,
`11` auth, `12` geo, `13` not found, `14` disk, `15` dependency/ffmpeg,
`16` unsupported, `17` no streams, `130` cancelled/interrupted by user.

## 8. Limits, timeouts, and recovery

| Limit | Default | Notes |
|-------|---------|-------|
| Max line bytes | 1,048,576 (1 MiB) | Both request and client read paths; oversized input gets `message_too_large` and the connection is closed |
| Max concurrent clients | 32 | Extra connections receive a `busy` error and close |
| Per-client outbound event queue | 256 | Coalesces/drops progress first; lifecycle preserved where possible |
| Request/response timeout | 30 s server message, client default 300 s | Client raises `timeout`; callers may override |
| Idle client timeout | 900 s | Configurable with `yoink serve --idle-timeout` |
| Request id | ≤ 128 chars | Validated |
| URL | ≤ 4096 chars, HTTP(S) only | Rejects whitespace, control characters, non-HTTP(S), missing host |
| Max concurrent downloads | 1 (config default), 1–16 validated | Worker pool size from `[download].max_concurrent_downloads` |

Lifecycle and recovery:

- `yoink serve` handles `SIGINT`/`SIGTERM` (and `SIGBREAK` on Windows): it
  stops accepting clients, closes sessions, cancels active downloads, kills
  child process trees, marks remaining active items/records `interrupted`,
  persists queue state, releases the store lock, and removes the Unix socket.
- On start, queue items left `running` and history records left `running` from a
  previous process are normalized to `interrupted`; they can be retried via
  `item.retry`.
- A crash leaves the OS to release the advisory lock and the stale socket is
  cleaned on the next start. Process exit escalates from graceful termination
  to process-tree kill so yt-dlp/ffmpeg children do not survive.

## 9. Security boundary and threat model

The local IPC endpoint is a **single-user trust boundary**: any process running
as the same OS user can connect, exactly as it can run the CLI or edit local
config. The protocol still enforces defense in depth:

- **No network listener:** no `AF_INET`/`AF_INET6` socket and no public bind.
- **User-only endpoint:** `0600` Unix socket in a user-only directory, peer UID
  validation where supported, user-scoped named pipe/ACL on Windows.
- **Single writer:** advisory store lock plus legacy `yoinktui` coexistence
  check; prevents two writers corrupting shared queue/history.
- **Strict allowlist:** unknown params and forbidden keys (raw yt-dlp arguments,
  cookies/cookie paths/browser cookie extraction, proxy, output/download dirs,
  templates, command/executable/shell) are rejected with `forbidden`.
- **Output policy:** output templates are generated inside the configured
  download directory; enqueue verifies the resolved parent stays within it.
- **No remote command execution:** hooks are configured only in the local
  engine config and run argv-style without a shell; they cannot be configured
  or triggered with arbitrary commands through RPC. Webhooks are configured
  locally only.
- **Bounded inputs and queues:** line size, request id/URL/title lengths,
  client count, event queue, idle timeout, and message timeout prevent trivial
  memory/CPU exhaustion or slow-client stalls.
- **Redaction:** protocol error messages and logs/support bundles redact
  credentials, auth headers, tokens, cookie/proxy values, and URL query/fragment
  secrets (see `diagnostics.md`).
- **No auth claims:** v1.1 has no user authentication because it is local
  single-user IPC. Remote/multi-user access is out of scope and requires a
  separate ADR with authentication, TLS/reverse proxy, quotas, and sandboxing.

Known residual risks (accepted for local single-user IPC): any same-user
process can control downloads within configured policy; a compromised local
account can already modify config/queue/history directly. On POSIX systems
where peer credentials are unavailable, file permissions on the socket and
parent directory are the boundary.

## 10. Compatibility and versioning

- `v` is the major version. Clients must reject an unexpected major and the
  daemon rejects unknown majors. Minor protocol additions (`protocol_minor`)
  and additive JSON fields are backward compatible within v1; clients must
  ignore unknown fields.
- `yoink-engine` is versioned separately from the `yoinktui` product package;
  both are released together from this monorepo in v1.1 with the same release
  version.
- Existing v1 queue (`<data>/queue.json`), history (`<data>/library.db`),
  config (`<config>/config.toml`), and state paths stay readable/writable in
  v1.1. `yoinktui` package/CLI and `yoinktui.backend.*` imports remain
  compatible shims to `yoink_engine`. Any path migration is deferred to v1.2.

## 11. Python SDK quick reference

```python
from yoink_engine.client import EmbeddedEngineClient, RemoteEngineClient

with RemoteEngineClient(socket_path=None) as client:  # attaches to 'yoink serve'
    hello = client.hello_info
    assert hello["protocol_version"] == 1
    item = client.enqueue("https://example.com/v", mode="audio")
    result = client.wait_for_item(item["id"], timeout=60)
    print(result["status"], result.get("path"))

with EmbeddedEngineClient() as client:  # in-process, no daemon needed
    print(client.status()["queue_count"])
```

The SDK exposes `hello`, `status`, `snapshot`, `probe`, `enqueue`,
`queue_list`, `queue_get`, `pause`, `resume`, `cancel`, `retry`, `remove`,
`history_list`, `history_get`, `history_stats`, `shutdown_daemon`, `resync`,
`add_event_listener`, `add_disconnect_listener`, `wait_for_event`,
`wait_for_item`, and `reconnect` (remote).

## 12. Open M0 decisions resolved here

- **`yoinkd`:** implemented as a real console entry point equivalent to
  `yoink serve` (`yoink_engine.cli:daemon_main`), not just documentation.
- **`yoink <URL>` one-shot:** supported in v1.1 as a convenience that attaches
  to a running daemon or embeds `EngineService` for that invocation. One-shot
  JSON/human output is engine CLI output, separate from legacy `yoinktui URL`.
- **Explicit startup:** `yoink serve` is explicit; no implicit auto-spawn until
  the v2.0 desktop sidecar lifecycle.
- **Hook shape:** list of argv-template commands plus optional webhook URL with
  timeout/retries in `[hooks]` (see configuration docs); all disabled by default.
- **Windows pause fallback:** native `NtSuspendProcess`/`NtResumeProcess` is used
  where available; `capabilities.pause_resume` is false when unavailable and
  clients receive an `unsupported` error rather than silently pretending to
  pause. Cancel/retry remains available as the fallback.
- **Paths:** existing `yoinktui` paths stay unchanged in v1.1; any `yoink` path
  migration is v1.2 work.
