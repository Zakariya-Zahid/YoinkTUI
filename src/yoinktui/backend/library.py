"""Compatibility shim — the implementation lives in :mod:`yoink_engine.library`."""

# ruff: noqa: F401

from __future__ import annotations

import sys

import yoink_engine.library as _impl
from yoink_engine.library import HistoryRecord, HistoryStatus, LibraryStore

sys.modules[__name__] = _impl
