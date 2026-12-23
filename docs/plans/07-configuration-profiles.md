# Module 07 — Configuration & Profiles

> Status: 🟢 v1.0 stable; v1.1 engine/hooks/logging/daemon keys implemented ·
> Phase: 1/6 · Primary files:
> `packages/engine/src/yoink_engine/config.py` (`AppConfig`),
> `presets.py`, `src/yoinktui/backend/config.py` (compatibility shim)
>
> Remaining unchecked items are config schema migration and the settings UI.
> WS 07.5 is implemented in v1.1; v1.2 adds WS 07.6 for clipboard settings and
> naming/path migration decisions.

## 1. Purpose

Own **how the user and the environment configure the app**: paths, quality,
containers, presets/profiles, defaults, and precedence rules.

## 2. Current state

- `AppConfig` is a per-instance `slots` dataclass defined in
  `packages/engine/src/yoink_engine/config.py`; `yoinktui.backend.config` is a
  compatibility shim re-exporting it.
- Full TOML schema lives in `yoink_engine/config.py` with XDG paths
  (`$XDG_CONFIG_HOME/yoinktui/config.toml`), validation, warnings, and the
  v1.1 `[download].max_concurrent_downloads`, `[logging]`, `[hooks]`, and
  `[daemon].socket` keys.
- Precedence is **CLI flag > env var > TOML file > default**. `YOINK_*` env
  aliases mirror every legacy `YOINKTUI_*` key and add engine keys
  (`YOINK_HOOK_WEBHOOK_URL`, `YOINK_HOOK_TIMEOUT`, `YOINK_HOOK_RETRIES`,
  `YOINK_DAEMON_SOCKET`, `YOINK_MAX_CONCURRENT_DOWNLOADS`, `YOINK_LOG_LEVEL`,
  `YOINK_LOG_ENABLED`); if both prefixes are set, `YOINK_*` wins.
- Both CLIs support `--config`, `--print-config`, `--write-default-config`,
  `--doctor`, plus policy/network/UI flags (engine CLI also exposes
  `--verbose`/`--no-log`/`--support-bundle`).
- Invalid values warn and fall back to defaults; a malformed file never crashes.
- Download dir defaults to `~/Videos/yoinktui/` and is created on startup.
- Last URL is stored under `$XDG_STATE_HOME/yoinktui/state.json`.
- v1.1 paths remain compatible with v1.0; any `yoink`-named path migration and
  schema-version migration are deferred to v1.2 (WS 07.6/07.4).
- Built-in presets (`music`, `archive`, `mobile`) are merged with user-defined
  `[presets.<name>]` tables; the format screen can apply a preset from a modal,
  and the action bar shows the active profile.
- `--print-config` and `--write-default-config` include the effective preset
  tables, so the generated TOML documents the full policy.

## 3. Goals

- One documented configuration system with clear precedence:
  **CLI flag > env var > config file > built-in default**.
- Reusable **profiles/presets** ("Music", "Archive", "Mobile", "Best").
- Every download policy knob lives here and is consumed by module 01.

**Non-goals:** secret management beyond cookies-path references (module 01).

## 4. Workstreams

### WS 07.1 — Config object — **[P0]**
- [x] Make `AppConfig` a per-instance object (no shared mutable class default).
- [x] Define the full schema: see below.
- [x] Path resolution respecting `XDG_CONFIG_HOME` / `XDG_DATA_HOME`
      (plus `XDG_STATE_HOME` for the last-URL state).

Draft schema (`config.toml`):

```toml
[general]
theme = "dark"
default_mode = "video"        # video | vonly | audio
confirm_quit = true

[download]
dir = "~/Videos/yoinktui"
quality_cap = 1080            # 0 = best
container = "mkv"             # mkv | mp4 | auto
audio_format = "mp3"          # mp3 | m4a | opus | flac
audio_quality = "0"
concurrent_fragments = 4
max_concurrent_downloads = 1  # engine workers, 1..16
rate_limit = ""               # e.g. "5M"
write_subtitles = false
embed_metadata = true
embed_thumbnail = false
keep_original = false

[network]
proxy = ""
cookies_from_browser = ""     # chrome | firefox | brave | …
cookies_file = ""
impersonate = ""

[logging]                     # v1.1
level = "INFO"                # DEBUG | INFO | WARNING | ERROR | CRITICAL
enabled = true
max_bytes = 1000000           # >= 1024
backup_count = 3              # 0..20

[hooks]                       # v1.1, disabled by default
commands = []                 # argv-style templates; see docs/contracts/hooks.md
webhook_url = ""              # optional JSON POST target
timeout = 10.0                # 0 < timeout <= 120 per attempt
retries = 0                   # 0..5 extra attempts

[daemon]                      # v1.1
socket = ""                   # empty = platform default local IPC endpoint

[ui]
ascii = false
no_color = false
show_preview = true

[presets.mobile]
mode = "video"
quality_cap = 720
container = "mp4"
audio_format = "m4a"
description = "720p MP4/AAC for phones and tablets"
```

Built-ins are `music`, `archive`, and `mobile`; a `[presets.<name>]` table
overrides only the keys it sets and adds new presets alongside them.

### WS 07.2 — Loader & precedence — **[P0]**
- [x] TOML loader with validation and helpful error messages.
- [x] Env-var overrides (`YOINKTUI_DOWNLOAD_DIR`, …).
- [x] CLI overrides (module 09) merged last.
- [x] `yoinktui --print-config` / `--write-default-config` (with module 09).

### WS 07.3 — Profiles / presets — **[P1]**
- [x] Named profiles selectable in the UI (mode + container + cap bundle).
- [x] Ship built-ins; allow user-defined profiles in config.
- [x] Show the active profile in the action bar.

### WS 07.4 — Migration & robustness — **[P1]**
- [ ] Config schema version + migration on upgrade.
- [x] Fall back to defaults on parse errors, surface a warning (never crash).
- [~] Validate paths are writable; create dirs with correct perms.

### WS 07.5 — v1.1 engine and integration settings — **[P0]**
- [x] Add `[download].max_concurrent_downloads` (default `1`, validated
      `1..16`) and report invalid values with a warning + default fallback.
- [x] Define and validate the completion-hook configuration: argv-style command
      templates, optional HTTP(S) webhook URL, timeout (`0 < timeout <= 120`),
      retries (`0..5`), disabled by default. Secrets are redacted in logs and
      support bundles; `--print-config` remains the effective-config view for
      v1 compatibility, with warnings documented in
      [`docs/contracts/hooks.md`](../contracts/hooks.md).
- [x] Add logging controls (`[logging].level`, `enabled`, `max_bytes`,
      `backup_count`, plus `--verbose`/`--no-log`) shared by TUI, engine CLI,
      and daemon (module 12).
- [x] Add optional daemon/engine settings (`[daemon].socket` override, engine
      config/data path compatibility with v1.0 paths) and support `YOINK_*` env
      overrides for every engine/legacy setting while honoring existing
      `YOINKTUI_*` values (`YOINK_*` wins).
- [x] Update `yoink`/`yoinktui` `--write-default-config` and `--print-config`
      coverage, env/CLI precedence tests, README config reference, and hooks
      documentation. Config schema-version migration remains WS 07.4/07.6.

### WS 07.6 — v1.2 adoption settings & naming migration — **[P0]**
- [ ] Add clipboard-watch settings with safe defaults (disabled, opt-in) for
      module 09 WS 09.5.
- [ ] Decide and document whether v1.2 migrates default config/data/state paths
      from `yoinktui` to `yoink`; if so, implement backward-compatible detection
      and migration from existing v1 files without data loss.
- [ ] Add schema-version migration support (with WS 07.4) and update tests/docs
      for v1.0/v1.1 → v1.2 upgrades.
- [ ] Add settings validation/key coverage needed by the v2.0 desktop client and
      sidecar packaging.

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M1 — Config exists | WS 07.1–07.2 | TOML file drives cap/container/dir; precedence tested |
| M2 — Profiles | WS 07.3 | ≥ 3 presets usable from the UI |
| M3 — Safe upgrades | WS 07.4 | Bad config never crashes; migration tested |
| M4 — Engine/integration config (v1.1) | WS 07.5 | Concurrency, hooks, logging, and daemon keys round-trip and validate |
| M5 — Adoption config (v1.2) | WS 07.6 | Clipboard settings, path migration decision, and upgrade tests complete |

## 6. Acceptance criteria

- Changing `quality_cap`/`container` in `config.toml` changes the yt-dlp command.
- No download policy remains hardcoded in `screens.py`.
- `AppConfig` is never shared between two app instances (tested).

## 7. Dependencies

- Module 01 (consumes policy), 03 (state), 08 (persist last-used), 09 (CLI
  flags), 12 (logging), 13 (engine/daemon).

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Config sprawl | Keep the schema minimal; document each key |
| Silent misconfig | Validate loudly, warn, fall back |
| Path/security issues | No shell interpolation; explicit types |

## 9. Metrics

- % of downloads using a non-default profile.
- Config parse error rate (target → 0 with warnings).

## 10. Open questions

- Do we ship a config *write* path in-app (settings screen) or editor-only?
- Is a profile a full bundle or a diff over defaults?
