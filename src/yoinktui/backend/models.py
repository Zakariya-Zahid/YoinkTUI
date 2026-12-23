"""Compatibility shim — the implementation lives in :mod:`yoink_engine.models`."""

# ruff: noqa: F401

from __future__ import annotations

import sys

import yoink_engine.models as _impl
from yoink_engine.models import FormatInfo, MediaInfo, _int, _num, _text

sys.modules[__name__] = _impl
