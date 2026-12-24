# Releasing Yoink Engine & Yoink TUI

This checklist is for maintainers cutting a release from the Yoink monorepo.
`yoink-engine` (the standalone engine CLI/SDK/daemon) and `yoinktui` (the
terminal product, which depends on `yoink-engine`) are versioned and released
together with the same version from this repository. The tag-triggered release
workflow builds both workspace packages and uploads/publishes both artifacts;
registry publication uses the repository's configured PyPI Trusted Publishing
environment.

## 1. Prepare

- [ ] `git status` is clean and you are on `main`.
- [ ] Bump `version` in **both** version sources:
      - `packages/engine/pyproject.toml` (`yoink-engine`)
      - `pyproject.toml` (`yoinktui`)
      Each package's `__init__.__version__` reads metadata via
      `importlib.metadata`; do not hardcode the version elsewhere.
      `tests/test_packaging.py` enforces that both packages report the same
      release version.
- [ ] `uv lock` if dependencies/workspace metadata changed (and keep
      `scripts/check_release.sh`'s `--locked` sync green).
- [ ] Update `CHANGELOG.md`: promote `[Unreleased]` to
      `[X.Y.Z] — "<codename>"` and add comparison links.
- [ ] Update `ROADMAP.md`, `docs/plans/` statuses/checkboxes, and the module
      index if release scope changed.
- [ ] Update `SECURITY.md` supported-version table and scope notes if needed.

```bash
./scripts/check_release.sh   # runs the full local gate below
```

## 2. Full local gate

```bash
uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run mypy src packages/engine/src
uv run pytest -q --cov --cov-report=term-missing
uv run coverage report --fail-under=60
uv run coverage report --include="*/yoink_engine/*" --fail-under=80
rm -rf dist && uv build --all-packages --out-dir dist
```

Expected artifacts in `dist/`:

- `yoink_engine-<version>-py3-none-any.whl` + sdist
- `yoinktui-<version>-py3-none-any.whl` + sdist

`tests/engine/test_windows_ipc.py` is skipped on Linux/macOS; the Windows CI job
(`windows-latest`, Python 3.12) runs the core/engine/process-control/named-pipe
suite. Confirm that job is green before tagging.

## 3. Verify the built wheels

Always install into throwaway environments — never test from the editable
checkout.

### Engine + TUI wheel set

```bash
uv venv /tmp/yoink-release --python 3.12
uv pip install --python /tmp/yoink-release/bin/python dist/*.whl

/tmp/yoink-release/bin/yoinktui --version
/tmp/yoink-release/bin/yoinktui --print-config | head -10
/tmp/yoink-release/bin/yoink --version
/tmp/yoink-release/bin/yoink --help
/tmp/yoink-release/bin/yoink serve --help
/tmp/yoink-release/bin/yoink --print-config | head -20
/tmp/yoink-release/bin/yoink --doctor || true
/tmp/yoink-release/bin/python - <<'PY'
from importlib.metadata import version
from importlib.resources import files

assert version("yoinktui") == version("yoink-engine")
pkg = files("yoinktui")
assert pkg.joinpath("tui", "app.tcss").is_file()
assert pkg.joinpath("assets", "logo-dark.png").is_file()

import yoink_engine.cli
import yoink_engine.client
import yoink_engine.daemon
import yoink_engine.diagnostics
import yoink_engine.service

print("packaged data files and engine modules: OK")
PY
```

### Engine-only wheel

The engine package must install and run with no Textual/TUI dependency:

```bash
uv venv /tmp/yoink-engine-release --python 3.12
uv pip install --python /tmp/yoink-engine-release/bin/python dist/yoink_engine-*.whl

/tmp/yoink-engine-release/bin/yoink --version
/tmp/yoink-engine-release/bin/yoink serve --help
/tmp/yoink-engine-release/bin/python - <<'PY'
import importlib.util
import sys

import yoink_engine.cli
import yoink_engine.client
import yoink_engine.daemon
import yoink_engine.diagnostics
import yoink_engine.service

assert "textual" not in sys.modules, "engine imported textual"
assert importlib.util.find_spec("textual") is None, "Textual was installed"
assert importlib.util.find_spec("yoinktui") is None, "yoinktui was installed"
print("engine-only imports: OK")
PY
```

CI runs equivalent workspace build/install/entry-point/package-data/version/
import checks for both the combined and engine-only wheels in the `packaging`
job on every push/PR.

## 4. v1.1 manual pre-release QA

Run on Linux and macOS; run the engine/platform subset on Windows (or confirm
the Windows CI run and a clean install):

- [ ] Legacy `yoinktui` TUI still opens, URL → probe → format → download works,
      queue/library/playlist/clip flows unchanged, snapshots unchanged.
- [ ] Legacy headless CLI: `yoinktui <URL>`, `-q`, `--json`, `--dry-run`,
      `--print-command`, batch/stdin, exit codes.
- [ ] Engine CLI/SDK: `yoink status`, `yoink probe URL`, `yoink queue ...`,
      `yoink history ...`, `yoink download URL`, `yoink <URL>`, embedded
      `EmbeddedEngineClient` + `RemoteEngineClient`.
- [ ] Daemon: `yoink serve` (and `yoinkd`) over Unix socket / named pipe, two
      simultaneous clients, SIGINT/SIGTERM, stale-socket cleanup, shutdown
      interrupts active items, `--socket` explicit attach-only behavior.
- [ ] Diagnostics: `yoink --doctor`, `yoinktui --doctor`, `--verbose`,
      rotating `<data>/logs/yoink.log*`, and `--support-bundle` created with
      cookies/proxy/webhook configured — verify secrets are redacted.
- [ ] Integrations: completion hook command, webhook, failing/timing-out hook
      does not change item status; 2+ concurrent downloads with pause one/cancel
      another.
- [ ] Upgrade: existing v1.0.0/v1.0.1 config/queue/history load successfully
      through both legacy `yoinktui` and engine paths.
- [ ] Security: socket/pipe user-only permissions, malformed/oversized/version-
      mismatched messages rejected, lock blocks concurrent engine/legacy writer,
      no TCP listener is opened.
- [ ] Windows: fresh `uv tool install yoink-engine`/`yoinktui`, `yoink --doctor`,
      daemon over default named pipe, process-tree cancel; confirm documented
      behavior when native pause is unavailable (`capabilities.pause_resume=false`).

## 5. Tag and publish

```bash
git tag -a vX.Y.Z -m "vX.Y.Z"
git push origin vX.Y.Z
```

The tag triggers `.github/workflows/release.yml`, which:

- verifies the tag matches the `version` in both workspace
  `pyproject.toml` files before building anything;
- builds workspace sdists + wheels with
  `uv build --all-packages --out-dir dist`;
- installs the combined wheels and the engine-only wheel into fresh venvs and
  runs version/entry-point/package-data/engine-module smoke checks without
  Textual/TUI in the engine-only venv;
- uploads `dist/*` as artifacts and creates the GitHub Release;
- publishes `dist/*` through the configured PyPI trusted-publishing step
  (currently `continue-on-error`; verify both `yoink-engine` and `yoinktui`
  appear/update as expected).

Post-tag verification:

- [ ] GitHub Release notes link to `CHANGELOG.md` and list both wheels/sdists.
- [ ] Verify PyPI publication (when enabled) and clean-environment
      `uv tool install yoink-engine` / `uv tool install yoinktui` /
      `pipx install yoinktui`, including Windows/macOS where available.
- [ ] Confirm `yoinktui --version` and `yoink --version` both report the
      release version.

## 6. Post-release

- [ ] Bump both `pyproject.toml` files on `main` to the next development
      version (or the planned next release version) and update `uv.lock`.
- [ ] Open a tracking issue for the next milestone.
- [ ] Close the release milestone.
