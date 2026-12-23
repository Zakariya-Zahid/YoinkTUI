"""Compatibility shim — the implementation lives in :mod:`yoink_engine.errors`."""

# ruff: noqa: F401

from __future__ import annotations

import sys

import yoink_engine.errors as _impl
from yoink_engine.errors import (
    BackendError,
    DownloadError,
    ErrorReason,
    classify_error,
)

sys.modules[__name__] = _impl
