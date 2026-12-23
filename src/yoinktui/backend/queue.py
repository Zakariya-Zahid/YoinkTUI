"""Compatibility shim — the implementation lives in :mod:`yoink_engine.queue`."""

# ruff: noqa: F401

from __future__ import annotations

import sys

import yoink_engine.queue as _impl
from yoink_engine.queue import (
    DownloadPolicy,
    DownloadQueue,
    QueueItem,
    QueueStatus,
    QueueStore,
    safe_filename,
)

sys.modules[__name__] = _impl
