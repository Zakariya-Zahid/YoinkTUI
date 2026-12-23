"""Yoink Engine — standalone local-first download engine.

The package is intentionally independent of Textual and of the terminal UI.
Clients use either the embedded :class:`~yoink_engine.service.EngineService` or
the client SDK in :mod:`yoink_engine.client`.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:  # pyproject.toml is the single source of truth for the version
    __version__ = version("yoink-engine")
except PackageNotFoundError:  # pragma: no cover - running from a raw source tree
    __version__ = "0.0.0+source"

__all__ = ["__version__"]
