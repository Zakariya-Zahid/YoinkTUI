"""Compatibility shim — the implementation lives in :mod:`yoink_engine.presets`."""

# ruff: noqa: F401

from __future__ import annotations

import sys

import yoink_engine.presets as _impl
from yoink_engine.presets import (
    DEFAULT_PRESETS,
    PRESET_KEYS,
    Preset,
    builtin_presets,
    preset_field_defaults,
)

sys.modules[__name__] = _impl
