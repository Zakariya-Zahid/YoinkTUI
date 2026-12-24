#!/usr/bin/env bash
# Run the full local release gate. See docs/RELEASING.md.
set -euo pipefail

cd "$(dirname "$0")/.."

uv sync --locked --dev
uv run ruff check .
uv run ruff format --check .
uv run mypy src packages/engine/src
uv run pytest -q --cov --cov-report=term-missing
uv run coverage report --fail-under=60
uv run coverage report --include="*/yoink_engine/*" --fail-under=80
rm -rf dist
uv build --all-packages --out-dir dist
