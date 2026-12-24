<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="src/yoinktui/assets/logo-dark.png">
    <img src="src/yoinktui/assets/logo-light.png" alt="YoinkTUI" width="420">
  </picture>
</p>

# Yoink

**Yoink Engine + Yoink TUI** — a local-first download ecosystem for YouTube
(and 1000+ sites) built on **yt-dlp** + **ffmpeg**.

> Yoink it. Keep it.

- **Yoink Engine** (`yoink_engine`, `yoink` CLI) is the primary product: a
  standalone local download service, daemon, Python SDK, and client CLI for
  scripts, automation, and future clients.
- **Yoink TUI** (`yoinktui`, formerly the whole product) is the separate
  terminal product and remains behavior-compatible in v1.1.
- **Yoink Desktop** is the planned v2.0 GUI client on top of the same local
  engine.

## Features

### Yoink Engine (v1.1)

- **Standalone local engine** — `EngineService` owns queue, workers, history,
  events, cancellation, concurrency, and hooks; `yoink_engine` has no Textual/UI
  imports.
- **Local daemon + IPC** — `yoink serve` (or the `yoinkd` alias) over a user-only
  Unix socket (Linux/macOS) or Windows named pipe; versioned NDJSON protocol;
  **no TCP listener** and no public server by default.
- **Engine CLI + Python SDK** — `yoink` for status, probe, queue/history
  operations, one-shot downloads (`yoink <URL>` or `yoink download <URL>`), and
  controls; `EmbeddedEngineClient`/`RemoteEngineClient` share one typed client
  surface.
- **Diagnostics & support** — rotating redacted logs (`--verbose`, `--no-log`),
  expanded `yoink --doctor`, and a redacted `yoink --support-bundle [PATH]`.
- **Engine-owned hooks** — opt-in command and webhook completion hooks after
  queue/history state is saved; hook failures never change download status.
- **Bounded concurrency** — `[download].max_concurrent_downloads` (default 1,
  validated 1–16) with per-item pause/resume/cancel/retry/remove.
- **Cross-platform process control** — POSIX process groups; Windows process
  trees with native pause/resume where available and tree termination on
  cancel/shutdown.
- **Compatibility** — v1.0 config, queue, history, `yoinktui` CLI/flags, and
  `yoinktui.backend.*` shims keep working; a single-writer lock prevents the
  legacy TUI and engine from writing shared stores concurrently.

### Yoink TUI

- **Paste URL → See formats → Download** — clean three-screen flow
- **Clip downloads** — pick a start/end range to grab just the useful part of a long podcast or tutorial
- **Steam-style download manager** — per-stream queue, live speed/ETA/peak/disk tiles,
  overall progress, pause/resume, cancel, and a timestamped activity log
- **Persistent queue** — add several items, review/retry/remove them, clear the
  whole queue at once, resume interrupted or failed downloads after a restart,
  and multi-select rows for bulk remove/start actions
- **Playlist support** — preview a playlist, choose Video+Audio, Video Only, or
  Audio Only, pick a quality cap, and queue every entry sequentially; queue a
  selected subset with multi-select
- **History & library** — SQLite-backed history with search, details, open
  file/folder, copy URL, re-download, and delete
- **Presets** — built-in Music, Archive, and Mobile profiles plus your own
  `[presets.<name>]` bundles, selectable from the format screen
- **Config file** — quality cap, container, audio format, fragment concurrency,
  rate limit, metadata/thumbnail embedding, output directory, and defaults
- **Trustworthy failures** — typed errors with hints, startup dependency checks,
  and a `yoinktui --doctor` pre-flight report
- **Live thumbnail** — kitty graphics where supported, colored half-block fallback elsewhere (`textual-image`)
- **Format picker** — resolution, codec, size, and bitrate at a glance; one
  format maps to one download, so the format table itself stays single-select
- **Video + Audio / Video Only / Audio Only** modes
- **Real pause & resume** — suspends the whole yt-dlp process tree (POSIX
  process groups; native process suspension on Windows where available)

## Live Demo
<p align="center">
  Watch it: https://poxhtgeqmslrvczb.public.blob.vercel-storage.com/yoinktui_v1.mp4
</p>

## Screenshots

<p align="center">
 <img width="1920" height="1080" alt="main" src="https://github.com/user-attachments/assets/3ebfe306-4b5e-4d3f-b218-461a8a030fa4" />
<p align="center">
  <br>
  <img width="1920" height="1080" alt="Screenshot from 2026-11-06 01-32-54" src="https://github.com/user-attachments/assets/08a49626-5681-40b5-9604-c1dda23a1d3b" />
  <br><br>
<img width="1920" height="1080" alt="Download_Section" src="https://github.com/user-attachments/assets/23e77e8e-148c-418a-babc-a3bb86b24230" />
  <br>
  <img width="1920" height="1080" alt="Screenshot from 2026-11-06 01-33-28" src="https://github.com/user-attachments/assets/df43fc0d-d74a-4896-9e57-132b1880ceb6" />
 <br>
  <img width="1920" height="1080" alt="Screenshot from 2026-11-06 01-33-58" src="https://github.com/user-attachments/assets/22c00f08-28b4-4832-9e27-e375e2479af3" />
</p>

## Install

Requires Python 3.12+, `yt-dlp`, and `ffmpeg` on your `PATH`.

```bash
# Install the engine CLI/SDK alone (yoink, yoinkd)
uv tool install yoink-engine

# Install the terminal app (also installs yoink-engine and exposes yoink)
uv tool install yoinktui

# Or via pipx
pipx install yoinktui
```

Or install from source:

```bash
git clone https://github.com/Zakariya-Zahid/YoinkTUI.git
cd YoinkTUI
uv sync
uv tool install -e .
yoinktui --doctor
yoink --doctor
```

### Windows notes

Install `yt-dlp` and `ffmpeg` with your package manager of choice and ensure
both are on `PATH`, then verify with `yoink --doctor`. `uv tool install
yoink-engine` provides `yoink` and `yoinkd`; `uv tool install yoinktui` adds
the terminal app. Run the daemon in the foreground with `yoink serve`/`yoinkd`
or register `yoink serve` with Task Scheduler/logon startup; the default
per-user named pipe (`\\.\pipe\yoink-<user>`) needs no configuration. Pause uses
native Windows process suspension when available; if unavailable,
`capabilities.pause_resume=false` and `item.pause` returns `unsupported`, while
cancel/retry still work (no automatic stop/`--continue` fallback in v1.1). See
[`docs/contracts/local-protocol.md`](docs/contracts/local-protocol.md) for the
protocol and service-manager examples.

## Run

```bash
uv run yoinktui
```

Check the environment before the first download:

```bash
uv run yoinktui --doctor
```

`--doctor` verifies yt-dlp and ffmpeg, prints their versions, and checks that
the download directory is writable. Missing dependencies open a friendly
startup screen instead of a traceback.

## Yoink Engine (v1.1)

The engine is usable without Textual or the terminal UI:

```bash
# Run the local daemon in the foreground (yoinkd is an equivalent alias)
yoink serve

# Client commands against the running daemon (or in-process fallback)
yoink status
yoink probe "https://www.youtube.com/watch?v=..."
yoink queue add "https://www.youtube.com/watch?v=..." --wait
yoink queue list
yoink pause <id>
yoink history list

# One-shot download: attaches to a running daemon at the default endpoint,
# otherwise runs an embedded EngineService for this invocation only.
yoink download "https://www.youtube.com/watch?v=..."
yoink "https://www.youtube.com/watch?v=..."   # shorthand for `yoink download URL`

# Diagnostics
yoink --doctor
yoink --verbose status
yoink --support-bundle
```

The shorthand only inserts `download` when the first non-option token is an
HTTP(S) URL or `-`. Download-only options (`--dry-run`, `--print-command`,
`--mode`, `--preset`, `--title`, `--start`, `--end`, `--precise`, `--timeout`)
belong after `download` (or after the leading URL in shorthand form). Passing
`--socket` explicitly makes one-shot downloads attach-only (no embedded
fallback).

### Local IPC and security

- Linux/macOS: `$XDG_RUNTIME_DIR/yoink/engine.sock` (falling back to
  `$XDG_STATE_HOME/yoink/engine.sock` / `~/.local/state/yoink/engine.sock`).
- Windows: `\\.\pipe\yoink-<user>` with a user-scoped security descriptor.
- Endpoint overrides: `--socket PATH`, `[daemon].socket`, or
  `YOINK_DAEMON_SOCKET`.
- Sockets/pipes are user-only; on Linux peer UID is checked. The daemon holds
  `<data>/engine.lock` (mode `0600`) for its lifetime; a second engine or a
  running legacy `yoinktui` reports a clear locked error instead of corrupting
  shared queue/history.
- The RPC surface accepts structured commands only. Raw `--yt-dlp-arg`, cookie
  paths/browser extraction, proxies, executable paths, and output paths outside
  the configured download directory are rejected. There is **no TCP listener**
  or remote access in v1.1; any self-hosted/network mode needs a separate
  security decision (ADR 0002).
- Full protocol, startup/systemd/launchd/Task-Scheduler examples, limits, and
  reconnect/resync rules live in
  [`docs/contracts/local-protocol.md`](docs/contracts/local-protocol.md).

The v1 terminal app (`yoinktui`) stays a separate product in v1.1 and does not
attach to the daemon; full in-process adoption is planned for v1.2. Existing v1
data/config paths stay compatible.

### Python SDK

Both transports share one typed client surface:

```python
from yoink_engine.client import EmbeddedEngineClient, RemoteEngineClient

with RemoteEngineClient() as client:  # attaches to `yoink serve`
    print(client.hello_info["capabilities"])
    item = client.enqueue("https://example.com/v", mode="audio")
    result = client.wait_for_item(item["id"], timeout=60)
    print(result["status"], result.get("path"))

with EmbeddedEngineClient() as client:  # in-process, no daemon needed
    print(client.status()["queue_count"])
```

### Windows and platform behavior

- POSIX pause/resume/cancel use process groups (`SIGSTOP`/`SIGCONT`/`SIGTERM`
  with kill escalation); cancel also reaches child processes.
- Windows launches yt-dlp/ffmpeg in a new process group with
  `CREATE_NO_WINDOW` and UTF-8 child environment settings. Process-tree
  enumeration uses Toolhelp32; pause/resume uses native
  `NtSuspendProcess`/`NtResumeProcess` when available, and cancel/shutdown use
  `taskkill /T /F` with escalation.
- If native suspension is unavailable on a Windows host, the protocol
  advertises `capabilities.pause_resume=false` and `item.pause` returns an
  `unsupported` error instead of pretending to pause; cancel/retry remain
  available. The stop-and-`--continue` restart fallback is not automatic in
  v1.1.
- The Windows CI job covers backend/engine/CLI/packaging tests, process
  control, and named-pipe IPC. See
  [`docs/plans/v1.1.0-foundation.md`](docs/plans/v1.1.0-foundation.md) for the
  release QA matrix.

## Usage

1. **Paste a URL** — YouTube, Twitter/X, Vimeo, Twitch, TikTok, etc.
2. **Pick a format** — Table shows video & audio streams; arrow keys navigate, Enter selects
3. **Choose mode** — `Video+Audio` (default), `Video Only`, `Audio Only`
4. **Optional preset** — open the preset modal to apply Music, Archive, Mobile, or a user-defined bundle
5. **Optional clip** — press `C`, enter a start/end range, then Apply. Leave end blank to go to the end of the video.
6. **Download or queue** — start immediately, or add the item to the persistent queue. Playlist URLs can queue every entry as video+audio, video only, or audio only, with a quality cap such as 1080p or Best available. Playlist entries can also be queued as a multi-select subset.
7. **Resume / browse** — pending, interrupted, and failed queue items are offered on startup; the Library screen searches and acts on history.

### Multi-select actions

Queue and playlist tables support row selection:

- `Space` / `Enter` toggles the highlighted row.
- `Ctrl+A` selects all rows.
- `Ctrl+Shift+A` clears the selection.

Actions then operate on the selection:

- Queue screen: remove selected rows, start selected rows, or clear the selection.
- Playlist screen: queue selected entries, or clear the selection.

The format picker remains intentionally single-select because one chosen format
maps to one download; bulk format selection is not a queue action.

## Configuration

Yoink Engine and Yoink TUI share `$XDG_CONFIG_HOME/yoinktui/config.toml`
(usually `~/.config/yoinktui/config.toml`). Precedence, highest first:

1. CLI flags
2. environment variables (`YOINK_*` wins over legacy `YOINKTUI_*`)
3. the config file
4. built-in defaults

Create a default file with the current defaults:

```bash
yoinktui --write-default-config
yoink --write-default-config
```

Or write one by hand:

```toml
[general]
theme = "dark"            # dark, light, or a Textual theme name
default_mode = "video"    # video | vonly | audio

[download]
dir = "~/Videos/yoinktui"
quality_cap = 1080        # 0 = best available
container = "mkv"         # mkv (preferred) | mp4 | auto
audio_format = "mp3"      # mp3 | m4a | opus | flac | best
audio_quality = "0"
concurrent_fragments = 0  # 0 = yt-dlp default
max_concurrent_downloads = 1  # engine worker pool, 1..16
rate_limit = ""           # e.g. "5M"
write_subtitles = false
embed_metadata = true
embed_thumbnail = false
keep_original = false

[network]
proxy = ""
cookies_from_browser = ""  # browser name, e.g. "firefox" or "chrome:PROFILE"
cookies_file = ""          # exported Netscape cookies.txt, e.g. "~/cookies.txt"
impersonate = ""           # client to impersonate, e.g. "chrome"

[logging]
level = "INFO"            # DEBUG | INFO | WARNING | ERROR | CRITICAL
enabled = true            # false disables file logging
max_bytes = 1000000       # rotation threshold per file (>= 1024)
backup_count = 3          # 0..20 rotated files retained

[hooks]
commands = []             # argv-style templates, e.g. ["notify-send Yoink {title}"]
webhook_url = ""          # optional HTTP(S) POST target
timeout = 10.0            # per-attempt timeout, 0 < timeout <= 120
retries = 0               # extra attempts after failure, 0..5

[daemon]
socket = ""               # optional local socket/named-pipe override

[ui]
show_preview = true
image_mode = "auto"  # auto | kitty | sixel | halfcell
ascii = false
no_color = false

# Built-ins are music, archive, and mobile. Override only the keys you want,
# or add a new preset name.
[presets.phone]
mode = "video"
quality_cap = 480
container = "mp4"
audio_format = "m4a"
description = "Small MP4 for an older phone"
```

Presets bundle mode, quality cap, container, audio format, and post-processing
switches. Apply one from the format screen; the action bar shows the active
profile. Built-ins can be overridden with `[presets.music]`,
`[presets.archive]`, or `[presets.mobile]`.

Environment overrides use the same names with a `YOINKTUI_` prefix (legacy)
or `YOINK_` prefix (engine): `YOINKTUI_DOWNLOAD_DIR`/`YOINK_DOWNLOAD_DIR`,
`YOINK_QUALITY_CAP`, `YOINK_CONTAINER`, `YOINK_AUDIO_FORMAT`, `YOINK_PROXY`,
and so on. If both prefixes are set, `YOINK_*` wins.

Engine-only environment overrides:

- `YOINK_MAX_CONCURRENT_DOWNLOADS`
- `YOINK_LOG_LEVEL`, `YOINK_LOG_ENABLED` (plus `DEBUG=yoink` for DEBUG logs)
- `YOINK_HOOK_WEBHOOK_URL`, `YOINK_HOOK_TIMEOUT`, `YOINK_HOOK_RETRIES`
- `YOINK_DAEMON_SOCKET`

Useful commands:

```bash
yoinktui --print-config          # show the merged result
yoinktui --config ./test.toml    # use a different file
yoinktui --doctor                # check dependencies + paths + engine status

yoink --print-config              # same merged config (engine output)
yoink --config ./test.toml status
yoink --doctor
```

Hooks are disabled by default. See
[`docs/contracts/hooks.md`](docs/contracts/hooks.md) for the `[hooks]` schema,
placeholders, environment variables, webhook payload, failure policy, and
`notify-send`/`osascript`/custom-script/webhook examples.

Logging and diagnostics details (redaction rules, bundle contents, doctor
fields) are documented in
[`docs/contracts/diagnostics.md`](docs/contracts/diagnostics.md).

Download policy can also be set per run:

```bash
yoinktui --quality-cap 720 --container mp4 --audio-format m4a
yoinktui --concurrent-fragments 4 --rate-limit 5M
```

Defaults: 1080p cap, `mkv`, `mp3`, `~/Videos/yoinktui`.

### Data and resume

Runtime data lives under `$XDG_DATA_HOME/yoinktui/` (usually
`~/.local/share/yoinktui/`):

- `queue.json` — persistent download queue; pending, interrupted, and failed
  items are offered for resume on startup.
- `library.db` — SQLite download history used by the Library screen and engine.
- `logs/yoink.log` (plus rotated `yoink.log.1`, …) — structured, redacted logs.
- `engine.lock` — single-writer coexistence lock between the engine and legacy
  TUI runs.

State lives under `$XDG_STATE_HOME/yoinktui/`: `state.json` (last URL) and
`last_error.txt` (redacted last fatal/probe error). Support bundles are written
to the current directory by default.

Downloads use yt-dlp `--continue`, so a partially written `.part` file resumes
where it left off. Quitting mid-download records the active item as
`interrupted` in history; queued downloads are offered for resume on the next
launch. Engine-owned items recover the same way after daemon restart.

### Legacy YoinkTUI Headless CLI & Automation

The v1.0 `yoinktui` CLI keeps its existing headless behavior in v1.1 for
scripts, cron jobs, and terminal automation without launching the TUI. For new
automation prefer the engine CLI (`yoink`) and daemon/SDK described above.

```bash
# Direct download using your config defaults
yoinktui "https://www.youtube.com/watch?v=..."

# Custom output directory, format selector, or mode
yoinktui URL -o ~/Downloads -f bestvideo+bestaudio
yoinktui URL -m audio --preset music

# Automation: stream progress as NDJSON or run quietly
yoinktui URL --json
yoinktui URL --quiet

# Inspection and command preview
yoinktui URL --dry-run
yoinktui URL --dry-run --print-command

# Batch downloads from a file or stdin
yoinktui --batch-file urls.txt
cat urls.txt | yoinktui -

# Playlists
yoinktui "https://www.youtube.com/playlist?list=..." --yes-playlist --playlist-items 1-5

# Force launching the TUI with a prefilled URL
yoinktui URL --tui
```

Structured exit codes are returned for scripting (`0`: success, `10`: network, `11`: auth/cookies, `12`: geo, `13`: not found, `14`: disk, `15`: dependency missing, `16`: unsupported URL, `17`: no streams, `130`: cancelled).

### Cookies and proxy

Some sites need a logged-in browser session or a different network:

```bash
# Read cookies directly from a logged-in browser profile
yoinktui --cookies-from-browser firefox
yoinktui --cookies-from-browser "firefox:/path/to/profile" \
  --proxy socks5://127.0.0.1:1080

# Or use a Netscape cookies.txt exported by a browser extension
yoinktui --cookies ~/cookies.txt
```

The same values can live in `[network]`. `cookies_from_browser` accepts
yt-dlp browser names: `chrome`, `firefox`, `edge`, `brave`, or
`browser:profile`. A `cookies.txt` file must go in `cookies_file` (or
`--cookies`), **not** in `cookies_from_browser`; pointing the browser option at
a file makes yt-dlp reject every URL. Extra yt-dlp flags can be passed with
`--yt-dlp-arg=...` (repeatable).

yt-dlp is updated frequently to keep up with site changes. If downloads start
failing across many sites, update it first (`yt-dlp -U`, or
`uv tool install --upgrade yt-dlp`).

### Thumbnails and terminal images

Thumbnails render with the terminal's native graphics protocol when it is
reliable, and fall back to colored half-block art otherwise. That means images
work in Konsole, GNOME Terminal/VTE, xterm, and similar terminals without any
extra setup.

The renderer can be forced in `[ui]` or with `YOINKTUI_IMAGE_MODE`:

```toml
[ui]
show_preview = true
image_mode = "auto"  # auto | kitty | sixel | halfcell
```

- `auto` — kitty graphics in Kitty/WezTerm/Ghostty, half blocks elsewhere.
- `kitty` — force the kitty graphics protocol.
- `sixel` — force sixel (for terminals such as foot or WezTerm).
- `halfcell` — always use colored half blocks; the safest option.

Set `show_preview = false` to hide thumbnails entirely.

### Udemy courses and lectures

Udemy needs a logged-in session and usually browser impersonation. The course
is the playlist, while individual lectures are the videos. See
[docs/guides/udemy.md](docs/guides/udemy.md) for cookie export, URL forms,
whole-course queueing, audio-only mode, and DRM limitations.

### TikTok / HTTP 403

TikTok's anti-bot layer sometimes rejects yt-dlp with
`HTTP Error 403: Forbidden` before it can read the video. That is a
TikTok-side block, not a YoinkTUI site limit. Log into TikTok in your
browser and use `--cookies-from-browser`, or try a VPN/proxy. The same URL
may work later without changes.

## Keyboard Shortcuts

| Key | Action |
|-----|--------|
| `Enter` | Submit URL / Select format |
| `↑/↓` | Navigate format table |
| `D` | Download the selected format |
| `Q` | Add the selected format to the queue |
| `C` | Set a clip start/end range |
| `V` / `O` / `A` | Video+Audio / Video Only / Audio Only |
| `Esc` | Back, cancel download, or quit from the URL screen |
| `P` / `Space` | Pause / resume download |
| `Ctrl+Q` | Quit app |
| `Ctrl+D` | Toggle dark/light theme |

In the queue and playlist tables, `Space` / `Enter` toggle row selection, `Ctrl+A`
selects all rows, and `Ctrl+Shift+A` clears the selection. The download screen keeps
its own `Space` pause/resume behavior.

## Architecture

```
packages/engine/
├── pyproject.toml       # yoink-engine workspace package (no Textual dependency)
└── src/yoink_engine/
    ├── service.py       # EngineService: queue workers, events, concurrency, hooks
    ├── queue.py         # QueueItem, DownloadPolicy, atomic queue persistence
    ├── library.py       # SQLite history, search, stats, interrupted recovery
    ├── config.py        # TOML schema, env/CLI precedence, XDG paths
    ├── ytdlp.py         # probe/playlist probe/download, progress parsing
    ├── process.py       # POSIX process groups + Windows process-tree control
    ├── protocol.py      # versioned NDJSON envelopes, validation, forbid rules
    ├── ipc.py           # Unix socket + Windows named-pipe streams/server
    ├── daemon.py        # EngineDaemon: sessions, events, shutdown
    ├── client.py        # EmbeddedEngineClient + RemoteEngineClient SDK
    ├── hooks.py         # argv-template command hooks + JSON webhooks
    ├── log.py           # rotating, redacted structured logging
    ├── diagnostics.py   # doctor report + redacted support bundle
    ├── locks.py         # single-writer engine/legacy coexistence lock
    ├── errors.py        # DownloadError/EngineError + ErrorReason taxonomy
    ├── models.py        # MediaInfo, FormatInfo, numeric coercions
    ├── presets.py       # built-in Music/Archive/Mobile bundles
    └── cli.py           # `yoink` client CLI + `serve` daemon + `yoinkd`
src/yoinktui/
├── app.py               # TUI app shell, per-instance config/state
├── __main__.py          # legacy `yoinktui` CLI, config precedence, --doctor
├── assets/              # App logo (light & dark variants)
├── backend/             # compatibility shims re-exporting yoink_engine modules
└── tui/
    ├── app.tcss         # All styles (Textual 8 compatible)
    ├── widgets.py       # FormatTable, InfoPanel, DownloadDashboard, queue rows
    └── screens.py       # URL/format/download/queue/playlist/library + modals
tests/
├── backend/             # legacy parser, models, config, queue, history, presets
├── engine/              # engine service, protocol, IPC, daemon/SDK, CLI, hooks,
│                        # diagnostics, compatibility/security, Windows named pipe
└── tui/                 # smoke, flow, URL validation, power-user flows, snapshots
docs/adr/                # 0001 history store, 0002 local engine, 0003 product split
docs/contracts/          # progress, selection, navigation, keys, local protocol,
                         # diagnostics, hooks
docs/plans/              # living module plans + v1.1/v1.2/v2.0 release plans
```

- **Engine first** — `EngineService` owns engine queue execution, history writes,
  event fan-out, cancellation, bounded concurrency, and hooks. The engine
  package is importable from a plain Python process with no Textual import and
  opens no TCP listeners.
- **Separate clients** — `yoink` CLI, `yoink serve` daemon, embedded Python SDK,
  and (in v1.2) the TUI all consume the engine. In v1.1 the legacy `yoinktui`
  path keeps its v1.0 behavior and screens; `yoinktui.backend.*` shims share the
  extracted backend code, and `engine.lock` prevents concurrent writers.
- **Legacy TUI path** — `DownloadScreen` still runs yt-dlp in a Textual worker
  thread (`@work(thread=True)`); v1.2 replaces this with in-process
  `EngineService` adoption (WS 03.6).
- **Progress** is parsed from yt-dlp's `--progress-template` stdout stream;
  the field order is frozen in [`docs/contracts/progress.md`](docs/contracts/progress.md).
- **Control** uses POSIX process groups (`SIGSTOP`/`SIGCONT`/`SIGTERM`) and
  Windows process-tree helpers (native suspension where available,
  `taskkill /T /F` escalation) so cancel leaves no orphan children.
- **Failures** are classified into network/geo/auth/not-found/disk/ffmpeg/
  unsupported buckets, each with a hint and suggested next step
- **Thumbnails** are fetched via `httpx` and rendered by `textual-image`; the
  renderer is selected by `[ui].image_mode`, with a half-block fallback for
  terminals whose graphics-protocol detection is unreliable.

## Development

```bash
uv sync --dev
uv run pytest -q --cov --cov-report=term-missing   # backend + engine + TUI + snapshots
uv run pytest --snapshot-update                    # accept intentional UI changes
uv run coverage report --fail-under=60                          # overall >= 60%
uv run coverage report --include="*/yoink_engine/*" --fail-under=80  # engine >= 80%
uv run ruff check .
uv run ruff format --check .
uv run mypy src packages/engine/src
uv build --all-packages --out-dir dist             # yoink-engine + yoinktui wheels
```

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs lint, format,
mypy, tests, and coverage gates on Linux and macOS for Python 3.12 and 3.13; a
Windows job runs the core, engine, process-control, and named-pipe IPC tests;
and a packaging job installs both workspace wheels in a clean venv and verifies
`yoinktui`/`yoink` entry points, matching versions, package data, and engine
modules, plus an engine-only wheel in a separate venv with no Textual or
`yoinktui` installed. The release checklist lives in
[`docs/RELEASING.md`](docs/RELEASING.md).

## Roadmap

See [ROADMAP.md](ROADMAP.md) and the per-module plans in
[docs/plans/](docs/plans/README.md). **v1.1.0 "Engine Foundation"** is release
prepared: both packages are versioned `1.1.0`, the standalone `yoink_engine`
service, local daemon/IPC, `yoink` CLI/SDK, diagnostics, hooks, concurrency,
and Windows process control are implemented, and the local gate plus combined
and engine-only clean-env wheel checks pass. Manual QA, the `v1.1.0` tag, and
publication remain. See the
[v1.1.0 release plan](docs/plans/v1.1.0-foundation.md). Full TUI adoption and
sidecar packaging follow in **v1.2 "Adoption"**, and **v2.0 Yoink Desktop**
builds the GUI on the same local engine.

## License

MIT — see [LICENSE](LICENSE).
