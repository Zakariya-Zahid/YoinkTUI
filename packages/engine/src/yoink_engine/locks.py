"""Single-writer locks for shared queue/history storage.

The engine and the legacy terminal app share the v1 data directory
(``$XDG_DATA_HOME/yoinktui``) during the v1.1 transition.  The engine holds an
exclusive advisory lock for its lifetime so two engine instances cannot write
the same queue/history, and legacy clients can check whether an engine is
running before they write.  The lock is released automatically by the OS if a
process crashes; the lock file itself is harmless and reused.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from yoink_engine.config import data_dir
from yoink_engine.errors import EngineError

if sys.platform == "win32":  # pragma: no cover - platform-specific
    import msvcrt
else:
    import fcntl

# Holder metadata lives in the first ``_LOCK_OFFSET`` bytes.  On Windows the
# byte-range lock is placed at ``_LOCK_OFFSET`` so mandatory locks never block
# another handle from reading the holder metadata.
_LOCK_OFFSET = 4096
_O_BINARY = getattr(os, "O_BINARY", 0)


class StoreLocked(EngineError):
    """Raised when another live engine already owns the data stores."""

    def __init__(self, holder: dict[str, Any] | None = None, *, path: Path | None = None) -> None:
        self.holder = holder or {}
        self.path = path
        pid = self.holder.get("pid")
        purpose = self.holder.get("purpose", "engine")
        if pid:
            message = (
                f"Another {purpose} instance (pid {pid}) is already using the Yoink data stores."
            )
        else:
            message = "Another Yoink engine instance is already using the data stores."
        super().__init__(
            message,
            code="locked",
            reason="locked",
            hint="Stop the running engine/legacy Yoink process, then retry.",
            action="Run 'yoink status' to inspect the running daemon.",
        )


def default_lock_path() -> Path:
    """Default engine/legacy shared-store lock file."""
    return data_dir() / "engine.lock"


def _read_holder(path: Path) -> dict[str, Any]:
    fd: int | None = None
    try:
        fd = os.open(path, os.O_RDONLY | _O_BINARY)
        raw = os.read(fd, _LOCK_OFFSET)
    except OSError:
        return {}
    finally:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)
    try:
        parsed = json.loads(raw.rstrip(b"\x00 \t\r\n").decode("utf-8"))
    except (ValueError, UnicodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


class StoreLock:
    """Exclusive, non-blocking advisory lock guarding shared store writes."""

    def __init__(self, path: Path | None = None, *, purpose: str = "engine") -> None:
        self.path = (path or default_lock_path()).expanduser()
        self.purpose = purpose
        self._fd: int | None = None
        self.holder: dict[str, Any] = {}

    @property
    def locked(self) -> bool:
        return self._fd is not None

    def acquire(self) -> None:
        if self._fd is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | _O_BINARY, 0o600)
        if sys.platform == "win32":  # pragma: no cover - Windows-only
            # msvcrt.locking() locks a byte range that must exist in the file.
            try:
                self._ensure_lock_byte(fd)
            except OSError:
                os.close(fd)
                raise
        try:
            self._try_lock(fd)
        except OSError:
            holder = _read_holder(self.path)
            os.close(fd)
            raise StoreLocked(holder, path=self.path) from None
        self._fd = fd
        self.holder = {
            "pid": os.getpid(),
            "purpose": self.purpose,
            "version": 1,
        }
        with contextlib.suppress(OSError):
            payload = json.dumps(self.holder).encode("utf-8")
            if sys.platform == "win32":  # pragma: no cover - Windows-only
                # Keep the locked byte intact and fixed-size so a second
                # handle can read metadata without touching _LOCK_OFFSET.
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, payload.ljust(_LOCK_OFFSET, b" "))
            else:
                os.ftruncate(fd, 0)
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, payload)
            os.fsync(fd)
        with contextlib.suppress(OSError):
            os.chmod(self.path, 0o600)

    def release(self) -> None:
        fd = self._fd
        self._fd = None
        if fd is None:
            return
        with contextlib.suppress(OSError):
            self._unlock(fd)
        with contextlib.suppress(OSError):
            os.close(fd)

    def __enter__(self) -> StoreLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()

    @staticmethod
    def _ensure_lock_byte(fd: int) -> None:
        """Make sure the byte-range lock offset exists on Windows."""
        if sys.platform != "win32":  # pragma: no cover - Windows-only
            return
        if os.fstat(fd).st_size <= _LOCK_OFFSET:
            os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
            os.write(fd, b"\0")

    @staticmethod
    def _try_lock(fd: int) -> None:
        if sys.platform == "win32":  # pragma: no cover - Windows-only
            os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _unlock(fd: int) -> None:
        if sys.platform == "win32":  # pragma: no cover - Windows-only
            os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)


def engine_lock_is_held(path: Path | None = None) -> bool:
    """Return whether another process currently holds the engine lock.

    Legacy ``yoinktui`` uses this as a read-only coexistence guard: if the
    engine daemon is running it must not write the shared queue/history.
    """
    target = (path or default_lock_path()).expanduser()
    if not target.exists():
        return False
    try:
        fd = os.open(target, os.O_RDWR | _O_BINARY)
    except OSError:
        return False
    try:
        if sys.platform == "win32":  # pragma: no cover - Windows-only
            try:
                StoreLock._ensure_lock_byte(fd)
            except OSError:
                return False
        try:
            StoreLock._try_lock(fd)
        except OSError:
            return True
        else:
            with contextlib.suppress(OSError):
                StoreLock._unlock(fd)
            return False
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def lock_holder(path: Path | None = None) -> dict[str, Any]:
    """Return metadata about the lock holder (may be stale after a crash)."""
    return _read_holder((path or default_lock_path()).expanduser())


__all__ = [
    "StoreLock",
    "StoreLocked",
    "default_lock_path",
    "engine_lock_is_held",
    "lock_holder",
]
