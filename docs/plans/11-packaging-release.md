# Module 11 — Packaging, Release & Distribution

> Status: 🟡 v1.0 stable; v1.1 release prepared (manual QA/tag/publish pending)
> · Phase: 0/6 · Primary files: `pyproject.toml`,
> `packages/engine/pyproject.toml`, `dist/`, `.github/workflows/release.yml`,
> `docs/RELEASING.md`, `SECURITY.md`
>
> WS 11.6 release preparation is complete: workspace dual-wheel builds,
> combined + engine-only fresh-venv checks, version/notes/docs updates, and
> install notes are in place; remaining work is cross-platform manual QA and
> v1.1.0 tag/publish. v1.2 adds WS 11.7 sidecar/bundled-engine packaging; v2.0
> adds WS 11.8 desktop installers and updates.

## 1. Purpose

Own **getting Yoink Engine, Yoink TUI, and Yoink Desktop into users' hands**:
build config, versioning, changelog, release automation, and distribution
channels.

## 2. Current state

- Workspace monorepo: in-tree `packages/engine` builds `yoink-engine`
  (`yoink` + `yoinkd` scripts, no runtime dependencies); root `pyproject.toml`
  builds `yoinktui` (`yoinktui` + `yoink`/`yoinkd` scripts, depends on
  workspace `yoink-engine`) with `uv_build`. `uv build --all-packages --out-dir
  dist` produces both sdists + wheels; root `pyproject.toml` still declares
  `yoink-engine` as a workspace dependency for locking/sync.
- Versions are `1.1.0` for both root `yoinktui` and the `yoink-engine` workspace
  package; each `__init__.__version__` reads its package metadata via
  `importlib.metadata`, and `tests/test_packaging.py` enforces that both
  packages report the same release version. `uv.lock` reflects both `1.1.0`
  workspace entries.
- First public release is v1.0.0 with `Development Status :: 5 -
  Production/Stable`; `yoink-engine` uses `4 - Beta` during v1.1.
- `CHANGELOG.md`, `LICENSE` (MIT), classifiers, keywords, and project URLs are
  in place.
- The `yoinktui` wheel contains `tui/app.tcss` and logo assets; the engine wheel
  contains the standalone `yoink_engine` modules with no runtime dependencies.
  CI's `packaging` job builds both workspace packages, installs the combined
  wheels into a fresh venv and verifies `yoinktui --version`/`--print-config`,
  `yoink --version`/`--help`, `yoink serve --help`, `yoink --doctor`, package
  data, matching package versions, and engine module imports; it installs the
  engine-only wheel into a second fresh venv and verifies the `yoink` entry
  point and imports without Textual or `yoinktui` present. `release.yml`
  performs the same combined + engine-only verification before publishing both
  wheels/sdists.
- `yoinktui --doctor` and `yoink --doctor` report dependency versions, config
  paths, download dir writability, engine/protocol versions, logs/socket, and
  redacted diagnostics.
- Automated tag-based release workflow `.github/workflows/release.yml` with PyPI
  Trusted Publishing and GitHub Release generation.
- `SECURITY.md` defines vulnerability disclosure policy and now covers local
  engine IPC, RPC restriction, and redaction scope for v1.1.
- **Windows notes (v1.1):** install Python 3.12+, `yt-dlp`, `ffmpeg` on `PATH`;
  `uv tool install yoink-engine` gives `yoink`/`yoinkd`; `yoink serve` or
  `yoinkd` runs the daemon over the user-scoped named pipe
  `\\.\pipe\yoink-<user>` (Task Scheduler/logon script supported). Pause uses
  native process suspension when available; otherwise clients see
  `capabilities.pause_resume=false` and `item.pause` returns `unsupported`;
  cancel/shutdown terminate the process tree via `taskkill /T /F`, and
  cancel/retry remain available. No automatic stop/`--continue` fallback in
  v1.1. Paths with spaces/Unicode are covered by process and named-pipe tests.
- **Service-manager examples (v1.1):** optional systemd user-unit, launchd
  LaunchAgent, and Windows Task Scheduler/logon guidance lives in
  [`docs/contracts/local-protocol.md`](../contracts/local-protocol.md).

## 3. Goals

- Reproducible builds and a documented release process.
- One source of truth for the version.
- Easy install: `uv tool install yoinktui`, pipx, and later standalone engine
  packages/sidecars and desktop installers.
- Paired artifacts: legacy terminal product stays installable; engine ships as
  wheel/CLI/SDK and later as a self-contained sidecar for the desktop client.

**Non-goals (v1.1):** bundling yt-dlp/ffmpeg binaries in the wheel. Standalone
sidecar packaging and desktop installers are planned in v1.2/v2.0 (WS 11.7 and
11.8).

## 4. Workstreams

### WS 11.1 — Versioning & metadata — **[P0]**
- [x] Single-source the version (pyproject as the source; `__init__` reads it
      via `importlib.metadata`).
- [x] Add `CHANGELOG.md` (Keep a Changelog) and maintain through v1.0.0.
- [x] Add `classifiers`, `keywords`, `license` file, `urls` to `pyproject.toml`.

### WS 11.2 — Build correctness — **[P0]**
- [x] Verify wheel contains `tui/app.tcss` (package data) — test that
      `importlib.resources` can read it from an installed wheel.
- [x] Add a `--doctor` dependency check (shared with modules 01/12).
- [x] Clean the stale `dist/`; document workspace build via
      `uv build --all-packages --out-dir dist` (both `yoink-engine` and
      `yoinktui` artifacts).
- [x] Add a test/CI step that installs both workspace wheels in a fresh venv
      and runs `--version`/entry-point/package-data/import checks (CI
      `packaging` job; local equivalent in `docs/RELEASING.md`).

### WS 11.3 — Release automation — **[P1]**
- [x] GitHub Actions release workflow on tag: build, test, publish to PyPI
      (trusted publishing), attach artifacts, create GitHub Release from changelog.
- [x] Enforce semver tags; a `release` checklist doc (`docs/RELEASING.md`).
- [~] Nightly/dev builds published to TestPyPI (optional).

### WS 11.4 — Distribution channels — **[P1]**
- [x] Document `uv tool install`, `pipx install`, and release distribution.
- [ ] Provide a `Dockerfile` for headless/CLI use (ties to module 09/13).
- [x] Standalone notes for Windows (pause/resume strategy, ffmpeg/yt-dlp install,
      named-pipe/daemon usage) in README, module 11 current state, and
      `docs/contracts/local-protocol.md`.

### WS 11.5 — Supply chain & trust — **[P2]**
- [x] Dependency pinning policy + `uv lock` in CI; Dependabot/renovate.
- [ ] Signed releases / SLSA-style provenance (stretch).
- [x] SECURITY.md with a vulnerability reporting path.

### WS 11.6 — v1.1 release preparation — **[P0]**
- [x] Prepare `[1.1.0] — "Engine Foundation"` release notes covering the
      standalone engine, engine CLI/SDK, local daemon/RPC, diagnostics, Windows
      process control/CI, hooks/concurrency, and preserved legacy TUI behavior.
      (`CHANGELOG.md` promoted to `[1.1.0]` with comparison links; both package
      versions and `uv.lock` are `1.1.0`.)
- [x] Update workspace build/CI packaging to include `yoink_engine`
      service/protocol/client/CLI modules and legacy `yoinktui` packages; the
      fresh-venv install verifies `yoinktui --version`, `yoink --version`,
      `yoink --help`, `yoink --doctor`, `yoink serve --help`, package data,
      matching package versions, and engine imports. Packaging also verifies an
      engine-only wheel in a separate venv without Textual/`yoinktui` (CI
      `packaging` job and `release.yml`; local wheel build + clean-env checks
      verified on Linux).
- [~] Confirm the fresh-venv/legacy CLI smoke matrix on Linux/macOS/Windows at
      release time (Linux combined + engine-only clean-env checks and isolated
      legacy CLI/daemon smoke verified locally; macOS/Windows clean-env runtime
      QA remains release QA).
- [x] Publish Windows installation and platform-limitation notes; document
      optional systemd user-unit/launchd daemon startup examples.
- [x] Update `docs/RELEASING.md` (remove stale “not on PyPI” wording), add
      v1.1 workspace build/manual QA/pre-release checks, and document
      engine-only wheel verification.
- [x] Confirm legacy v1.0.0/v1.0.1 config/queue/history compatibility in
      automated upgrade tests and local isolated clean-env smoke (both legacy
      and engine paths loaded seeded v1 data).
- [ ] Confirm published upgrade/install from v1.0.0/v1.0.1, tag `v1.1.0`, and
      verify the release workflow publishes cleanly only after the gate and
      manual QA pass.

### WS 11.7 — v1.2 sidecar packaging & adoption release — **[P0]**
- [ ] Define release artifacts: `yoink-engine` wheel/package + legacy/updated
      `yoinktui` package + self-contained engine sidecar executable for Linux,
      macOS, and Windows (bundled Python runtime, `yoink serve`/client entry
      points, version/health metadata).
- [ ] Choose and document the sidecar bundler (e.g., PyInstaller/Nuitka/other);
      make builds reproducible/checksummed and test artifact layout with paths
      containing spaces/Unicode.
- [ ] Define the `yt-dlp`/`ffmpeg` strategy for sidecar/desktop use (bundle vs.
      discover/manage at runtime) including licensing/update implications.
- [ ] Add clean-environment smoke tests on all OSes: sidecar starts/answers
      handshake, downloads via fake yt-dlp, emits events, and shuts down cleanly.
- [ ] Prepare `[1.2.0] — "Adoption"` release notes covering TUI engine
      migration, sidecar packaging, API stabilization, clipboard watch, and
      completions; verify upgrades from v1.0/v1.1; update `docs/RELEASING.md`;
      tag `v1.2.0` after the gate passes.

### WS 11.8 — v2.0 desktop distribution & updates — **[P0]**
- [ ] Produce Linux/macOS/Windows installers/bundles for Yoink Desktop that
      include the engine sidecar and required metadata/licenses.
- [ ] Implement code signing/notarization, checksums, signed update manifests,
      and a reproducible release pipeline for desktop artifacts.
- [ ] Test clean-VM install, upgrade, rollback/failure, uninstall, path/Unicode
      cases, and non-admin users; document offline install.
- [ ] Coordinate with module 14 WS 14.6 on release notes, `CHANGELOG.md`,
      `docs/RELEASING.md`, and `v2.0.0` tagging/publishing.

## 5. Milestones

| Milestone | Scope | Exit criteria |
|-----------|-------|---------------|
| M1 — Clean metadata | WS 11.1–11.2 | One version source; CSS ships in wheel |
| M2 — Automated release | WS 11.3 | Tag → PyPI + GitHub Release, no manual steps |
| M3 — Multiple channels | WS 11.4–11.5 | Documented installs + Dependabot active |
| M4 — v1.1 release | WS 11.6 | `yoink_engine`/`yoink` + legacy `yoinktui` artifacts verified on all platforms; tag/notes/checklist complete |
| M5 — v1.2 sidecar release | WS 11.7 | Self-contained sidecar builds/runs on all 3 OSes; v1.2 release verified |
| M6 — v2.0 desktop distribution | WS 11.8 | Signed installers + update path verified on all 3 OSes |

## 6. Acceptance criteria

- `uv build --all-packages --out-dir dist && uv pip install dist/*.whl` yields
  working `yoinktui` and `yoink_engine`/`yoink`/`yoinkd` entry points.
- Installed wheel can load `app.tcss` from any working directory.
- A tagged release publishes without manual file juggling.
- v1.1 artifacts expose the engine CLI/daemon/SDK modules and work on Windows,
  macOS, and Linux with documented external yt-dlp/ffmpeg requirements.
- v1.2 sidecar executable works on Linux/macOS/Windows without relying on the
  host Python installation; v2.0 installers bundle the sidecar and support
  signed updates.

## 7. Dependencies

- Module 10 (tests must pass before publish), 01/12 (`--doctor` and
  diagnostics), 13 (engine/daemon/service modules to package), 03/05/08 (v1.2
  TUI migration), 14 (v2.0 desktop app).

## 8. Risks & mitigations

| Risk | Mitigation |
|------|------------|
| Missing package data | Wheel-install test in CI |
| Version drift | Single source + `--version` test |
| External deps confusion | `--doctor` + prominent README requirements |
| Sidecar bundle bloat/AV false positives/missing libs | Evaluate bundler early; clean-VM smoke tests; sign artifacts; document yt-dlp/ffmpeg strategy |
| Desktop update/supply-chain compromise | Signed manifests/installers + checksums + notarization; staged release checklist |

## 9. Metrics

- Releases per quarter; time from tag to published; install failures reported.

## 10. Open questions

- Publish engine under which PyPI name/scope? Resolved in ADR 0003 /
  `pyproject.toml`: package name `yoink-engine` (import `yoink_engine`, CLI
  `yoink`/`yoinkd`) while `yoinktui` remains for the terminal product; confirm
  registry name availability/publishing credentials at release time.
- Which sidecar bundler and `yt-dlp`/`ffmpeg` bundling/managed-install strategy
  gives a reliable zero-setup install without excessive size/licensing issues?
- Which signing/notarization and auto-update channels do we support per OS?
