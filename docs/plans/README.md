# Module Plans — Index & Conventions

This folder holds one **living plan per module**. They are intentionally modular:
each document covers a durable area of the product, is owned by whoever touches
that code, and is updated continuously rather than "completed".

---

## How to use these documents

1. **Find your module** in the table below and open its doc.
2. Read *Current state* so you know what already exists.
3. Work the lowest-numbered **`P0`** task in *Workstreams*.
4. When you land a change: tick the checkbox, update *Current state* and *Metrics*,
   and reflect any status change in the index table here.
5. If a task grows a life of its own, promote it to a new workstream — don't
   inflate the parent.

## Conventions

- **Tags:** `**[P0]**` now/blocking · `**[P1]**` next · `**[P2]**` later.
- **Checkbox:** `[ ]` todo · `[~]` in progress · `[x]` done · `[!]` blocked · `[-]` dropped.
- **Workstream id:** `WS <module>.<n>` (e.g. `WS 05.3`).
- **File references** point at the primary code paths the module owns.
- Every module doc uses the same section skeleton (see *Template* below).

## Module index

| # | Module | Primary files | Status | Phase |
|---|--------|---------------|--------|-------|
| 01 | [Download Engine](01-download-engine.md) | `packages/engine/src/yoink_engine/ytdlp.py`, `process.py` | 🟢 | 1 |
| 02 | [Media Metadata & Extraction](02-media-metadata.md) | `packages/engine/src/yoink_engine/models.py`, `ytdlp.py` | 🟢 | 1 |
| 03 | [TUI Shell & Navigation](03-tui-shell.md) | `src/yoinktui/app.py`, `tui/screens.py` | 🟢 | 1 |
| 04 | [Format Picker & Preview](04-format-picker.md) | `src/yoinktui/tui/widgets.py` (`FormatTable`, `InfoPanel`, `ThumbnailCard`) | 🟡 | 2 |
| 05 | [Download Manager & Queue](05-download-manager.md) | `packages/engine/src/yoink_engine/queue.py`, `service.py`, `src/yoinktui/tui/widgets.py` (`DownloadDashboard`), `tui/screens.py` (`DownloadScreen`, `QueueScreen`) | 🟢 | 2 |
| 06 | [Theming, A11y & Keybindings](06-theming-accessibility.md) | `src/yoinktui/tui/app.tcss`, `src/yoinktui/app.py` | 🟢 | 4 |
| 07 | [Configuration & Profiles](07-configuration-profiles.md) | `packages/engine/src/yoink_engine/config.py`, `presets.py`, `src/yoinktui/backend/config.py` (shim) | 🟢 | 1 |
| 08 | [History, Library & Persistence](08-history-library.md) | `packages/engine/src/yoink_engine/library.py`, `queue.py`, `locks.py`, `src/yoinktui/tui/screens.py` (`LibraryScreen`) | 🟢 | 2 |
| 09 | [CLI & Automation](09-cli-automation.md) | `src/yoinktui/__main__.py`, `src/yoinktui/cli.py`, `packages/engine/src/yoink_engine/cli.py`, `hooks.py` | 🟢 | 3 |
| 10 | [Quality: Tests, CI & Types](10-quality-testing.md) | `tests/`, `pyproject.toml` tool config, `.github/workflows/` | 🟢 | 0 |
| 11 | [Packaging, Release & Distribution](11-packaging-release.md) | `pyproject.toml`, `packages/engine/pyproject.toml`, `dist/`, `.github/workflows/release.yml` | 🟡 | 0 |
| 12 | [Performance, Resources & Diagnostics](12-performance-diagnostics.md) | all; `packages/engine/src/yoink_engine/log.py`, `diagnostics.py` | 🟡 | 4 |
| 13 | [Engine Service & Local API](13-engine-service.md) | `packages/engine/src/yoink_engine/service.py`, `protocol.py`, `ipc.py`, `daemon.py`, `client.py`, `cli.py`, `packages/engine/pyproject.toml` | 🟡 | 5 |
| 14 | [Yoink Desktop (GUI client)](14-desktop-gui.md) | `packages/desktop/` (planned Tauri shell + shared web frontend) | ⚪ | 6 |

Status legend: 🟢 stable/implemented for current scope · 🟡 in progress
(remaining work or release pending) · 🔴 needs work · ⚪ planned.

Release-specific roadmaps live alongside the module plans:

- [v1.1.0 — "Engine Foundation"](v1.1.0-foundation.md) — standalone engine,
  local daemon/CLI/SDK, diagnostics, cross-platform control, hooks/concurrency;
  implementation, CI, packaging, version/changelog/docs, and clean-env wheel
  checks are green; manual QA/tag/publish pending.
- [v1.2.0 — "Adoption"](v1.2.0-adoption.md) — TUI in-process engine migration,
  sidecar packaging, API stabilization, clipboard watch/completions.
- [v2.0.0 — "Yoink Desktop"](v2.0.0-desktop.md) — cross-platform GUI client.

## Template

Every module doc uses this skeleton:

```markdown
# Module NN — Name
> Status · Phase · Owner · Primary files

## 1. Purpose
## 2. Current state
## 3. Goals / Non-goals
## 4. Workstreams        # checkbox tasks, tagged P0/P1/P2
## 5. Milestones         # table: milestone → scope → exit criteria
## 6. Acceptance criteria
## 7. Dependencies
## 8. Risks & mitigations
## 9. Metrics
## 10. Open questions
```
