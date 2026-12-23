"""Compatibility shim — the implementation lives in :mod:`yoink_engine.config`."""

# ruff: noqa: F401

from __future__ import annotations

import sys

import yoink_engine.config as _impl
from yoink_engine.config import (
    APP_NAME,
    AUDIO_FORMATS,
    CONTAINERS,
    IMAGE_MODES,
    MODES,
    SUPPORTED_BROWSERS,
    AppConfig,
    ConfigError,
    config_dir,
    config_to_dict,
    data_dir,
    default_config_path,
    default_download_dir,
    load_config,
    load_last_url,
    save_last_url,
    state_dir,
    state_file,
    to_toml,
    write_default_config,
)

sys.modules[__name__] = _impl
