# Security Policy

## Supported Versions

Security updates target the latest stable release line. `1.1.x` is the current
engine-foundation release line (v1.1.0 is prepared in the repository; the
version tag and registry publication remain pending); `1.0.x` remains supported
during the transition.

| Version | Supported          |
| ------- | ------------------ |
| 1.1.x   | :white_check_mark: |
| 1.0.x   | :white_check_mark: |
| < 1.0   | :x:                |

## Reporting a Vulnerability

If you discover a potential security vulnerability in Yoink Engine or Yoink TUI,
please do **not** open a public issue.

Instead, please report security vulnerabilities via GitHub Private Vulnerability
Reporting:
1. Navigate to the repository's [Security advisory tab](https://github.com/Zakariya-Zahid/YoinkTUI/security/advisories).
2. Click **Report a vulnerability**.
3. Provide details including:
   - A description of the vulnerability and its potential impact.
   - Exact steps or code to reproduce the behavior.
   - Affected versions and environment (OS, Python version, yt-dlp version).

Alternatively, email the maintainer directly at: `zakryiabukhari@gmail.com` with the subject `[SECURITY] Yoink Vulnerability Report`.

### Security Scope & Expectations

- **Engine local-IPC boundary (v1.1):** `yoink serve`/`yoinkd` expose local IPC
  only — Unix domain sockets on Linux/macOS and Windows named pipes — with
  user-only permissions, Linux peer-UID checks where available, and
  single-instance locking. There is **no TCP/HTTP listener, no public server,
  and no remote/multi-user authentication** in v1.1. Any 0.0.0.0/network bind,
  permission bypass, peer-credential bypass, stale-socket/symlink issue, or
  unauthenticated local access that exceeds the documented trust model is in
  scope for reporting.
- **RPC policy enforcement:** the local protocol is supposed to reject raw
  yt-dlp arguments, arbitrary cookie paths/browser extraction, proxies,
  executable paths, and output paths outside the configured download directory.
  Reports of validation bypasses, path traversal, arbitrary command execution,
  or unbounded resource consumption (message/line limits, client limits, slow
  clients, queue memory) are in scope.
- **Hooks are local trusted configuration:** `[hooks]` command templates run
  argv-style without a shell, webhooks POST to a configured HTTP(S) URL, and
  neither can be created/changed through RPC. Secrets/tokens in hook config or
  errors must not leak into logs or support bundles.
- **Secrets and diagnostics (v1.1):** logs and support bundles are designed to
  redact cookie paths/contents, proxy credentials, auth headers, tokens,
  URL query/fragment/userinfo secrets, PEM blocks, secret yt-dlp flag values,
  and secret-named environment variables; support bundles export only an
  allowlisted environment subset and never copy cookie/credential files.
  Redaction is best-effort pattern/key-based defense in depth. `--print-config`
  intentionally prints the effective local config for v1 compatibility, so do
  not share its output or commit config files containing webhook tokens or
  secrets. Report concrete redaction leaks with reproduction details.
- **Local data protection:** queues, history, config, logs, and support bundles
  are local files relying on the user's OS account permissions (with
  best-effort `0600`/`0700` for lock, socket, and support bundle files). A
  compromised local account or same-user process can already modify local
  config/queue/history and drive allowed engine operations; that is an accepted
  residual risk documented in `docs/contracts/local-protocol.md`.
- **Upstream tools:** Yoink Engine and Yoink TUI act as a frontend/orchestrator
  for `yt-dlp` and `ffmpeg`. Vulnerabilities within upstream tools should be
  reported directly to their respective upstream maintainers.
- **Cookie handling:** Cookie files and browser cookie extraction operate
  strictly under the user's local operating system permissions. Yoink does not
  transmit or store cookies outside local execution parameters. Cookie contents
  are never read by logging/diagnostics and cookie paths are removed from
  exported support-bundle config.
- **Remote/network modes:** self-hosted or network-facing operation is not
  enabled in v1.1. Any future remote mode requires a separate ADR covering
  authentication, TLS/reverse proxy, quotas, sandboxing, and a broader security
  review (see ADR 0002 and `docs/contracts/local-protocol.md`).
