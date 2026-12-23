"""Compatibility shim — the implementation lives in :mod:`yoink_engine.ytdlp`."""

# ruff: noqa: F401

from __future__ import annotations

import sys

import yoink_engine.ytdlp as _impl
from yoink_engine.ytdlp import (
    DL_TEMPLATE,
    MIN_YTDLP_VERSION,
    PP_TEMPLATE,
    STALE_YTDLP_DAYS,
    BackendError,
    DependencyReport,
    DependencyStatus,
    DownloadControl,
    PlaylistEntry,
    PlaylistInfo,
    ProgressEvent,
    ProgressKind,
    Section,
    _build_cmd,
    _capture,
    _parse_line,
    _to_float,
    audio_selector,
    check_dependencies,
    download,
    format_timecode,
    parse_timecode,
    probe,
    probe_playlist,
    resolve_merge_format,
    section_slug,
    section_spec,
    tool_available,
    tool_version,
    video_selector,
)

sys.modules[__name__] = _impl
