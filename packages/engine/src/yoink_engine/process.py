"""Cross-platform subprocess lifecycle and pause/resume/cancel control.

All platform-specific ``signal``/``killpg``/Win32 details live in this module
so the download engine and :class:`~yoink_engine.service.EngineService` only
talk to one small boundary.

POSIX uses process groups and ``SIGSTOP``/``SIGCONT``/``SIGTERM``. Windows uses
a new process group at launch, native process-tree suspension via
``NtSuspendProcess``/``NtResumeProcess``, and ``taskkill /T /F`` for tree
cleanup. Every operation is best-effort and reports failure rather than raising
platform errors to clients.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
from typing import Any

_PROCESS_SUSPEND_RESUME = 0x0800
_TH32CS_SNAPPROCESS = 0x00000002


def subprocess_start_options() -> dict[str, Any]:
    """Keyword arguments for :class:`subprocess.Popen` child isolation."""
    if sys.platform == "win32":  # pragma: no cover - Windows-only
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        )
        return {"creationflags": flags}
    return {"start_new_session": True}


def child_environment() -> dict[str, str]:
    """Environment for yt-dlp/ffmpeg children (UTF-8 friendly)."""
    env = dict(os.environ)
    if sys.platform == "win32":  # pragma: no cover - Windows-only
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def supports_pause_resume() -> bool:
    """Whether the current platform can suspend and resume a download."""
    if sys.platform == "win32":  # pragma: no cover - Windows-only
        return _windows_ntdll() is not None
    return hasattr(signal, "SIGSTOP") and hasattr(os, "killpg")


# ---------------------------------------------------------------------------
# Windows helpers (only called when sys.platform == "win32")
# ---------------------------------------------------------------------------


def _windows_ntdll() -> Any | None:  # pragma: no cover - Windows-only
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        return ctypes.WinDLL("ntdll")
    except Exception:
        return None


def _windows_process_ids(pid: int) -> list[int]:  # pragma: no cover - Windows-only
    """Return ``pid`` and all descendant process ids using Toolhelp32."""
    if sys.platform != "win32":
        return [pid]
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return [pid]
    children: dict[int, list[int]] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            current = int(entry.th32ProcessID)
            parent = int(entry.th32ParentProcessID)
            children.setdefault(parent, []).append(current)
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)

    result: list[int] = []
    stack = [pid]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        result.append(current)
        stack.extend(children.get(current, []))
    # Suspend/resume children before the parent so new children are not spawned
    # mid-operation; the caller decides ordering by reversing when needed.
    return result


def _windows_suspend_resume(pid: int, *, resume: bool) -> bool:  # pragma: no cover
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    ntdll = _windows_ntdll()
    if ntdll is None:
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    function = getattr(ntdll, "NtResumeProcess" if resume else "NtSuspendProcess")
    function.argtypes = [wintypes.HANDLE]
    function.restype = wintypes.LONG
    handle = kernel32.OpenProcess(_PROCESS_SUSPEND_RESUME, False, pid)
    if not handle:
        return False
    try:
        status = function(handle)
        return int(status) == 0
    finally:
        kernel32.CloseHandle(handle)


def _windows_pause_tree(pid: int) -> bool:  # pragma: no cover - Windows-only
    pids = _windows_process_ids(pid)
    return all(_windows_suspend_resume(child, resume=False) for child in reversed(pids))


def _windows_resume_tree(pid: int) -> bool:  # pragma: no cover - Windows-only
    pids = _windows_process_ids(pid)
    return all(_windows_suspend_resume(child, resume=True) for child in pids)


def _windows_terminate_tree(proc: subprocess.Popen[str]) -> None:  # pragma: no cover
    try:
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        with contextlib.suppress(OSError):
            proc.kill()


# ---------------------------------------------------------------------------
# Public process-control boundary
# ---------------------------------------------------------------------------


def _send_pid_signal(pid: int, sig: int) -> bool:
    """Send ``sig`` to a POSIX process group (falling back to the pid)."""
    if sys.platform == "win32":  # pragma: no cover - Windows-only
        return False
    try:
        pgid = os.getpgid(pid)
        os.killpg(pgid, sig)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, sig)
            return True
        except (ProcessLookupError, PermissionError, OSError):
            return False


def pause_process_tree(pid: int) -> bool:
    """Suspend a process and its descendants. Returns whether it succeeded."""
    if sys.platform == "win32":  # pragma: no cover - Windows-only
        return _windows_pause_tree(pid)
    if not hasattr(signal, "SIGSTOP"):
        return False
    return _send_pid_signal(pid, signal.SIGSTOP)


def resume_process_tree(pid: int) -> bool:
    """Resume a previously suspended process tree."""
    if sys.platform == "win32":  # pragma: no cover - Windows-only
        return _windows_resume_tree(pid)
    if not hasattr(signal, "SIGCONT"):
        return False
    return _send_pid_signal(pid, signal.SIGCONT)


def terminate_process(proc: subprocess.Popen[str]) -> bool:
    """Send a non-blocking termination request to a process tree."""
    if proc.poll() is not None:
        return False
    if sys.platform == "win32":  # pragma: no cover - Windows-only
        try:
            proc.terminate()
            return True
        except OSError:
            return False
    if hasattr(signal, "SIGTERM"):
        return _send_pid_signal(proc.pid, signal.SIGTERM)
    try:
        proc.terminate()
        return True
    except OSError:
        return False


def stop_process(proc: subprocess.Popen[str], *, grace: float = 5.0) -> None:
    """Terminate a process and its children, escalating to a forced kill."""
    if proc.poll() is not None:
        return

    if sys.platform == "win32":  # pragma: no cover - Windows-only
        _windows_terminate_tree(proc)
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            proc.wait(timeout=grace)
        if proc.poll() is None:
            with contextlib.suppress(OSError):
                proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                proc.wait(timeout=2)
        return

    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.terminate()
        except OSError:
            return
    try:
        proc.wait(timeout=grace)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            return
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=2)


def signal_interrupt(signum: int) -> None:  # pragma: no cover - tiny helper
    """Raise ``KeyboardInterrupt`` for signal handlers in daemons."""
    if signum in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
        raise KeyboardInterrupt
    if sys.platform == "win32" and signum == getattr(signal, "SIGBREAK", -1):
        raise KeyboardInterrupt


__all__ = [
    "child_environment",
    "pause_process_tree",
    "resume_process_tree",
    "stop_process",
    "subprocess_start_options",
    "supports_pause_resume",
    "terminate_process",
]
