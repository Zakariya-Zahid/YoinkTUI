"""Local-only IPC transports: Unix domain sockets and Windows named pipes.

No TCP/UDP listener is ever opened.  On POSIX, the socket is created with mode
0600 in a user-only directory and Linux peer credentials are checked when
available.  On Windows, a user-scoped named pipe is created with a user-only
security descriptor where possible (and a user-specific pipe name otherwise).

Both transports expose the same line-oriented byte-stream interface so the
daemon and client speak one NDJSON protocol everywhere.
"""

from __future__ import annotations

import contextlib
import os
import select
import socket
import stat
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Any

from yoink_engine.errors import EngineError


class LineTooLong(ValueError):
    """Raised when a peer sends a line larger than the protocol limit."""


class Stream:
    """Minimal line-oriented stream shared by all transports."""

    def readline(self, max_bytes: int, timeout: float | None = None) -> bytes | None:
        raise NotImplementedError

    def write_line(self, data: bytes, timeout: float | None = None) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def peer_uid(self) -> int | None:
        return None


# ---------------------------------------------------------------------------
# POSIX Unix domain sockets
# ---------------------------------------------------------------------------


def _create_unix_socket() -> socket.socket:
    """Create a POSIX stream socket (Windows uses named pipes instead)."""
    if sys.platform == "win32":  # pragma: no cover - POSIX-only transport
        raise RuntimeError("Unix domain sockets are unavailable on Windows")
    return socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)


def _current_uid() -> int | None:
    """Return the effective POSIX user id, or ``None`` on Windows."""
    if sys.platform == "win32":  # pragma: no cover - POSIX-only transport
        return None
    return os.getuid()


class UnixStream(Stream):
    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._buffer = bytearray()
        self._closed = False

    def _fill(self, timeout: float | None) -> bool:
        old = self._sock.gettimeout()
        self._sock.settimeout(timeout)
        try:
            chunk = self._sock.recv(65536)
        except TimeoutError:
            raise TimeoutError from None
        finally:
            with contextlib.suppress(OSError):
                self._sock.settimeout(old)
        if not chunk:
            return False
        self._buffer.extend(chunk)
        return True

    def readline(self, max_bytes: int, timeout: float | None = None) -> bytes | None:
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        while True:
            newline = self._buffer.find(b"\n")
            if newline != -1:
                if newline > max_bytes:
                    raise LineTooLong(f"line exceeds {max_bytes} bytes")
                line = bytes(self._buffer[:newline])
                del self._buffer[: newline + 1]
                if line.endswith(b"\r"):
                    line = line[:-1]
                return line
            if len(self._buffer) > max_bytes:
                raise LineTooLong(f"line exceeds {max_bytes} bytes")
            wait: float | None = None
            if deadline is not None:
                wait = max(0.0, deadline - time.monotonic())
                if wait <= 0 and not self._buffer:
                    raise TimeoutError
            try:
                alive = self._fill(wait)
            except TimeoutError:
                if deadline is not None and time.monotonic() >= deadline:
                    raise
                continue
            if not alive:
                return None

    def write_line(self, data: bytes, timeout: float | None = None) -> None:
        if self._closed:
            raise OSError("stream is closed")
        payload = data if data.endswith(b"\n") else data + b"\n"
        old = self._sock.gettimeout()
        self._sock.settimeout(timeout)
        try:
            self._sock.sendall(payload)
        finally:
            with contextlib.suppress(OSError):
                self._sock.settimeout(old)

    def peer_uid(self) -> int | None:
        if not hasattr(socket, "SO_PEERCRED"):
            return None
        try:
            raw = self._sock.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
            )
            _pid, uid, _gid = struct.unpack("3i", raw)
            return int(uid)
        except (OSError, ValueError):
            return None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(OSError):
            self._sock.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(OSError):
            self._sock.close()


class UnixServer:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self._sock: socket.socket | None = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # If we just created the directory, make it user-only.
        with contextlib.suppress(OSError):
            if self.path.parent.name in ("yoink", "yoinktui"):
                self.path.parent.chmod(0o700)
        if self.path.exists() or self.path.is_symlink():
            self._cleanup_stale()
        sock = _create_unix_socket()
        try:
            sock.bind(str(self.path))
            with contextlib.suppress(OSError):
                os.chmod(self.path, 0o600)
            sock.listen(64)
        except OSError:
            sock.close()
            raise
        self._sock = sock

    def _cleanup_stale(self) -> None:
        target = self.path
        try:
            info = target.lstat()
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(info.st_mode):
            raise EngineError(
                f"Socket path exists and is not a Unix socket: {target}",
                code="invalid_config",
                reason="invalid_config",
                action="Choose another --socket path.",
            )
        probe = _create_unix_socket()
        probe.settimeout(0.25)
        try:
            probe.connect(str(target))
        except OSError:
            # Nobody listening: stale socket left by a crash.
            with contextlib.suppress(OSError):
                target.unlink()
        else:
            probe.close()
            raise EngineError(
                f"Another engine is already listening on {target}",
                code="locked",
                reason="locked",
                action="Use 'yoink status' or choose another --socket.",
            )
        finally:
            with contextlib.suppress(OSError):
                probe.close()

    def accept(self, timeout: float = 0.5) -> Stream | None:
        sock = self._sock
        if sock is None:
            return None
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                readable, _, _ = select.select([sock], [], [], remaining)
            except (OSError, ValueError):
                return None
            if not readable:
                return None
            try:
                conn, _addr = sock.accept()
            except OSError:
                return None
            stream = UnixStream(conn)
            uid = stream.peer_uid()
            current_uid = _current_uid()
            if uid is not None and current_uid is not None and uid != current_uid:
                stream.close()
                if time.monotonic() >= deadline:
                    return None
                continue
            with contextlib.suppress(OSError):
                conn.settimeout(None)
            return stream

    def close(self) -> None:
        sock = self._sock
        self._sock = None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()
        with contextlib.suppress(OSError):
            if self.path.exists() and stat.S_ISSOCK(self.path.lstat().st_mode):
                self.path.unlink()


class UnixClientStream(UnixStream):
    pass


# ---------------------------------------------------------------------------
# Windows named pipes (ctypes, standard library only)
# ---------------------------------------------------------------------------

if sys.platform == "win32":  # pragma: no cover - exercised on Windows CI
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    PIPE_ACCESS_DUPLEX = 0x00000003
    PIPE_TYPE_BYTE = 0x00000000
    PIPE_READMODE_BYTE = 0x00000000
    PIPE_WAIT = 0x00000000
    PIPE_UNLIMITED_INSTANCES = 255
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    ERROR_FILE_NOT_FOUND = 2
    ERROR_PIPE_BUSY = 231
    ERROR_PIPE_CONNECTED = 535
    TOKEN_USER_CLASS = 1

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    class SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("Sid", ctypes.c_void_p),
            ("Attributes", wintypes.DWORD),
        ]

    class TOKEN_USER(ctypes.Structure):
        _fields_ = [("User", SID_AND_ATTRIBUTES)]

    _kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
    _kernel32.CreateNamedPipeW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(SECURITY_ATTRIBUTES),
    ]
    _kernel32.ConnectNamedPipe.restype = wintypes.BOOL
    _kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _kernel32.DisconnectNamedPipe.restype = wintypes.BOOL
    _kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _kernel32.WaitNamedPipeW.restype = wintypes.BOOL
    _kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    _kernel32.ReadFile.restype = wintypes.BOOL
    _kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    _kernel32.WriteFile.restype = wintypes.BOOL
    _kernel32.WriteFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    _kernel32.PeekNamedPipe.restype = wintypes.BOOL
    _kernel32.PeekNamedPipe.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.LocalFree.restype = ctypes.c_void_p
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.FlushFileBuffers.restype = wintypes.BOOL
    _kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    if hasattr(_kernel32, "CancelIoEx"):
        _kernel32.CancelIoEx.restype = wintypes.BOOL
        _kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _advapi32.OpenProcessToken.restype = wintypes.BOOL
    _advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _advapi32.GetTokenInformation.restype = wintypes.BOOL
    _advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    _advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG),
    ]

    def _current_user_sid_string() -> str | None:
        try:
            token = wintypes.HANDLE()
            if not _advapi32.OpenProcessToken(
                _kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)
            ):
                return None
            try:
                needed = wintypes.DWORD(0)
                _advapi32.GetTokenInformation(
                    token, TOKEN_USER_CLASS, None, 0, ctypes.byref(needed)
                )
                if not needed.value:
                    return None
                buffer = ctypes.create_string_buffer(needed.value)
                if not _advapi32.GetTokenInformation(
                    token,
                    TOKEN_USER_CLASS,
                    buffer,
                    needed.value,
                    ctypes.byref(needed),
                ):
                    return None
                token_user = ctypes.cast(buffer, ctypes.POINTER(TOKEN_USER)).contents
                sid_ptr = wintypes.LPWSTR()
                if not _advapi32.ConvertSidToStringSidW(token_user.User.Sid, ctypes.byref(sid_ptr)):
                    return None
                try:
                    return str(sid_ptr.value)
                finally:
                    _kernel32.LocalFree(sid_ptr)
            finally:
                _kernel32.CloseHandle(token)
        except Exception:
            return None

    def _user_only_security_attributes() -> tuple[SECURITY_ATTRIBUTES | None, Any]:
        sid = _current_user_sid_string()
        if not sid:
            return None, None
        sddl = f"D:P(A;;GA;;;{sid})"
        descriptor = ctypes.c_void_p()
        try:
            if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl, 1, ctypes.byref(descriptor), None
            ):
                return None, None
        except Exception:
            return None, None
        attrs = SECURITY_ATTRIBUTES(
            ctypes.sizeof(SECURITY_ATTRIBUTES),
            descriptor,
            False,
        )
        return attrs, descriptor

    class WinPipeStream(Stream):
        def __init__(self, handle: int) -> None:
            self._handle: Any = handle
            self._buffer = bytearray()
            self._closed = False

        @property
        def handle(self) -> Any:
            return self._handle

        def _peek(self) -> int:
            available = wintypes.DWORD(0)
            ok = _kernel32.PeekNamedPipe(
                self._handle,
                None,
                0,
                None,
                ctypes.byref(available),
                None,
            )
            if not ok:
                raise OSError("pipe is closed")
            return int(available.value)

        def _read_chunk(self, timeout: float | None) -> bytes | None:
            deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
            while True:
                try:
                    available = self._peek()
                except OSError:
                    return None
                if available > 0:
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError
                time.sleep(0.01)
            size = min(max(1, available), 65536)
            buf = ctypes.create_string_buffer(size)
            read = wintypes.DWORD(0)
            ok = _kernel32.ReadFile(self._handle, buf, size, ctypes.byref(read), None)
            if not ok:
                return None
            return bytes(buf.raw[: read.value])

        def readline(self, max_bytes: int, timeout: float | None = None) -> bytes | None:
            deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
            while True:
                newline = self._buffer.find(b"\n")
                if newline != -1:
                    if newline > max_bytes:
                        raise LineTooLong(f"line exceeds {max_bytes} bytes")
                    line = bytes(self._buffer[:newline])
                    del self._buffer[: newline + 1]
                    if line.endswith(b"\r"):
                        line = line[:-1]
                    return line
                if len(self._buffer) > max_bytes:
                    raise LineTooLong(f"line exceeds {max_bytes} bytes")
                wait = None
                if deadline is not None:
                    wait = max(0.0, deadline - time.monotonic())
                    if wait <= 0:
                        raise TimeoutError
                chunk = self._read_chunk(wait)
                if chunk is None:
                    return None
                self._buffer.extend(chunk)

        def write_line(self, data: bytes, timeout: float | None = None) -> None:
            if self._closed:
                raise OSError("stream is closed")
            payload = data if data.endswith(b"\n") else data + b"\n"
            view = memoryview(payload)
            offset = 0
            while offset < len(payload):
                chunk = bytes(view[offset:])
                written = wintypes.DWORD(0)
                ok = _kernel32.WriteFile(
                    self._handle,
                    chunk,
                    len(chunk),
                    ctypes.byref(written),
                    None,
                )
                if not ok or written.value == 0:
                    raise OSError("pipe write failed")
                offset += int(written.value)

        def close(self) -> None:
            if self._closed:
                return
            self._closed = True
            with contextlib.suppress(Exception):
                _kernel32.FlushFileBuffers(self._handle)
            with contextlib.suppress(Exception):
                _kernel32.DisconnectNamedPipe(self._handle)
            with contextlib.suppress(Exception):
                _kernel32.CloseHandle(self._handle)

    class WindowsPipeServer:
        def __init__(self, path: str | Path) -> None:
            self.path = str(path)
            self._closed = False
            self._lock = threading.Lock()
            self._pending_handle: Any = None
            self._attrs, self._descriptor = _user_only_security_attributes()
            # Create the first listening instance eagerly so clients can
            # connect as soon as the server object exists (mirrors Unix bind).
            try:
                self._pending_handle = self._create_pending()
            except OSError:
                self._pending_handle = None

        def _create_pending(self) -> Any:
            attrs = self._attrs if self._attrs is not None else None
            handle = _kernel32.CreateNamedPipeW(
                self.path,
                PIPE_ACCESS_DUPLEX,
                PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
                PIPE_UNLIMITED_INSTANCES,
                65536,
                65536,
                0,
                ctypes.byref(attrs) if attrs is not None else None,
            )
            if handle in (None, INVALID_HANDLE_VALUE, 0):
                raise OSError(
                    ctypes.get_last_error(),
                    "CreateNamedPipeW failed",
                )
            return handle

        def accept(self, timeout: float = 0.5) -> Stream | None:
            # ConnectNamedPipe blocks in this synchronous transport.  The
            # daemon's shutdown path cancels it through ``close()``, which also
            # owns and closes any handle that is still pending.
            with self._lock:
                if self._closed:
                    return None
                if self._pending_handle is None:
                    try:
                        self._pending_handle = self._create_pending()
                    except OSError:
                        return None
                handle = self._pending_handle
            ok = _kernel32.ConnectNamedPipe(handle, None)
            error = 0 if ok else ctypes.get_last_error()
            with self._lock:
                owns_handle = self._pending_handle == handle
                if owns_handle:
                    self._pending_handle = None
                closed = self._closed
            if not owns_handle:
                # close() already cancelled and closed this pending handle.
                return None
            if not ok and error not in (ERROR_PIPE_CONNECTED, 5):
                with contextlib.suppress(Exception):
                    _kernel32.CloseHandle(handle)
                return None
            if closed:
                with contextlib.suppress(Exception):
                    _kernel32.CloseHandle(handle)
                return None
            return WinPipeStream(handle)

        def close(self) -> None:
            with self._lock:
                if self._closed:
                    return
                self._closed = True
                pending = self._pending_handle
                self._pending_handle = None
            if pending is not None:
                with contextlib.suppress(Exception):
                    if hasattr(_kernel32, "CancelIoEx"):
                        _kernel32.CancelIoEx(pending, None)
                with contextlib.suppress(Exception):
                    _kernel32.CloseHandle(pending)
            if self._descriptor:
                with contextlib.suppress(Exception):
                    _kernel32.LocalFree(self._descriptor)

    def connect_win_pipe(path: str | Path, timeout: float = 5.0) -> Stream:
        name = str(path)
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            handle = _kernel32.CreateFileW(
                name,
                GENERIC_READ | GENERIC_WRITE,
                0,
                None,
                OPEN_EXISTING,
                0,
                None,
            )
            if handle not in (None, INVALID_HANDLE_VALUE, 0):
                return WinPipeStream(handle)
            error = ctypes.get_last_error()
            if error in (ERROR_FILE_NOT_FOUND, ERROR_PIPE_BUSY) and time.monotonic() < deadline:
                if error == ERROR_PIPE_BUSY:
                    wait_ms = int(min(250, max(1, (deadline - time.monotonic()) * 1000)))
                    _kernel32.WaitNamedPipeW(name, wait_ms)
                else:
                    time.sleep(0.02)
                continue
            if error in (ERROR_FILE_NOT_FOUND, ERROR_PIPE_BUSY):
                raise ConnectionError(f"Yoink daemon is not listening on {name}")
            raise ConnectionError(
                f"Could not connect to Yoink engine at {name} (Windows error {error})"
            )


# ---------------------------------------------------------------------------
# Discovery, factories, and matching client helpers
# ---------------------------------------------------------------------------


def default_socket_path(config: Any | None = None, override: str | Path | None = None) -> str:
    """Resolve the daemon endpoint (Unix socket path or Windows pipe name)."""
    configured = ""
    if override is not None:
        configured = str(override).strip()
    elif config is not None and config.socket_path:
        configured = str(config.socket_path).strip()
    if sys.platform == "win32":  # pragma: no cover - Windows-only
        if configured:
            if configured.startswith("\\\\.\\pipe\\"):
                return configured
            return f"\\\\.\\pipe\\{configured}"
        import getpass

        try:
            user = getpass.getuser()
        except Exception:
            user = os.environ.get("USERNAME", "user")
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in user) or "user"
        return f"\\\\.\\pipe\\yoink-{safe}"
    if configured:
        return str(Path(configured).expanduser())
    runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if runtime:
        return str(Path(runtime) / "yoink" / "engine.sock")
    state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(state) if state else Path.home() / ".local" / "state"
    return str(base / "yoink" / "engine.sock")


def create_server(path: str | Path) -> Any:
    if sys.platform == "win32":  # pragma: no cover - Windows-only
        return WindowsPipeServer(path)
    return UnixServer(path)


def connect_stream(path: str | Path, *, timeout: float = 5.0) -> Stream:
    if sys.platform == "win32":  # pragma: no cover - Windows-only
        return connect_win_pipe(path, timeout=timeout)
    sock = _create_unix_socket()
    sock.settimeout(timeout)
    try:
        sock.connect(str(path))
        sock.settimeout(None)
    except (OSError, TimeoutError) as exc:
        sock.close()
        raise ConnectionError(f"Could not connect to Yoink engine at {path}: {exc}") from exc
    return UnixClientStream(sock)


__all__ = [
    "LineTooLong",
    "Stream",
    "UnixServer",
    "UnixStream",
    "connect_stream",
    "create_server",
    "default_socket_path",
]
