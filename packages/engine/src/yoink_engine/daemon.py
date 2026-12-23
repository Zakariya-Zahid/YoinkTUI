"""Local daemon hosting :class:`EngineService` over Unix sockets/named pipes."""

from __future__ import annotations

import collections
import contextlib
import logging
import os
import platform
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from yoink_engine import __version__
from yoink_engine.config import AppConfig, load_config
from yoink_engine.errors import DownloadError, EngineError
from yoink_engine.ipc import LineTooLong, Stream, create_server, default_socket_path
from yoink_engine.log import get_logger, redact_text
from yoink_engine.protocol import (
    DEFAULT_IDLE_TIMEOUT,
    DEFAULT_MAX_CLIENTS,
    DEFAULT_MAX_OUTBOUND_EVENTS,
    MAX_LINE_BYTES,
    PROTOCOL_MINOR,
    PROTOCOL_VERSION,
    encode_message,
    error_response,
    event_envelope,
    extract_request_id,
    ok_response,
    parse_line,
    validate_request,
)
from yoink_engine.service import EngineService, engine_capabilities


class ClientSession:
    """One client connection with a bounded, coalescing event queue."""

    def __init__(
        self,
        stream: Stream,
        *,
        max_events: int = DEFAULT_MAX_OUTBOUND_EVENTS,
        logger: logging.Logger | None = None,
    ) -> None:
        self.stream = stream
        self.client_id = ""
        self.handshaken = False
        self.subscribed = False
        self.closed = False
        self._max_events = max_events
        self._events: collections.deque[dict[str, Any]] = collections.deque()
        self._cond = threading.Condition()
        self._write_lock = threading.Lock()
        self._logger = logger or get_logger("daemon")
        self._writer = threading.Thread(
            target=self._writer_loop,
            name="yoink-client-events",
            daemon=True,
        )
        self._writer.start()

    def send(self, message: dict[str, Any]) -> bool:
        if self.closed:
            return False
        try:
            with self._write_lock:
                self.stream.write_line(encode_message(message), timeout=10.0)
            return True
        except (OSError, TimeoutError, ValueError):
            self.close()
            return False

    def enqueue_event(self, envelope: dict[str, Any]) -> None:
        if self.closed or not self.subscribed:
            return
        with self._cond:
            if len(self._events) >= self._max_events:
                # Coalesce high-frequency progress events: replace the queued
                # progress for the same item if present, otherwise drop the
                # oldest queued progress event.  Lifecycle events are only
                # dropped if the queue contains no progress events at all.
                data = envelope.get("data") or {}
                item_id = data.get("id") if isinstance(data, dict) else None
                drop_index: int | None = None
                if envelope.get("event") == "progress" and item_id:
                    for index, queued in enumerate(self._events):
                        qdata = queued.get("data") or {}
                        if (
                            queued.get("event") == "progress"
                            and isinstance(qdata, dict)
                            and qdata.get("id") == item_id
                        ):
                            drop_index = index
                            break
                if drop_index is None:
                    for index, queued in enumerate(self._events):
                        if queued.get("event") == "progress":
                            drop_index = index
                            break
                if drop_index is None:
                    drop_index = 0
                del self._events[drop_index]
            self._events.append(envelope)
            self._cond.notify()

    def _writer_loop(self) -> None:
        while True:
            with self._cond:
                while not self._events and not self.closed:
                    self._cond.wait(timeout=0.5)
                if self.closed and not self._events:
                    return
                if not self._events:
                    continue
                batch = list(self._events)
                self._events.clear()
            for envelope in batch:
                if self.closed:
                    return
                if not self.send(envelope):
                    return

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        with self._cond:
            self._cond.notify_all()
        with contextlib.suppress(Exception):
            self.stream.close()
        if self._writer.is_alive() and threading.current_thread() is not self._writer:
            self._writer.join(timeout=1.0)


class EngineDaemon:
    """Hosts an :class:`EngineService` on a local IPC endpoint."""

    def __init__(
        self,
        config: AppConfig | None = None,
        *,
        socket_path: str | Path | None = None,
        service: EngineService | None = None,
        logger: logging.Logger | None = None,
        max_clients: int = DEFAULT_MAX_CLIENTS,
        max_events: int = DEFAULT_MAX_OUTBOUND_EVENTS,
        idle_timeout: float = DEFAULT_IDLE_TIMEOUT,
    ) -> None:
        self.config = config or load_config()
        self.endpoint = default_socket_path(self.config, socket_path)
        self.service = service or EngineService(self.config, logger=logger)
        self.logger = logger or get_logger("daemon")
        self.max_clients = max_clients
        self.max_events = max_events
        self.idle_timeout = idle_timeout
        self._server: Any = None
        self._shutdown_event = threading.Event()
        self._clients: set[ClientSession] = set()
        self._clients_lock = threading.Lock()
        self._started_at = datetime.now(UTC).isoformat(timespec="seconds")
        self._unsubscribe: Any = None
        self._serve_thread: threading.Thread | None = None
        self._started_event = threading.Event()
        self._start_error: BaseException | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @property
    def shutdown_requested(self) -> bool:
        return self._shutdown_event.is_set()

    def request_shutdown(self) -> None:
        self._shutdown_event.set()
        server = self._server
        if server is not None:
            with contextlib.suppress(Exception):
                server.close()
        with self._clients_lock:
            clients = list(self._clients)
        # Wake blocked readers/writers so shutdown completes promptly.
        for session in clients:
            if not session.handshaken:
                with contextlib.suppress(Exception):
                    session.close()

    def _hello_result(self, session: ClientSession | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "protocol_version": PROTOCOL_VERSION,
            "protocol_minor": PROTOCOL_MINOR,
            "engine_version": __version__,
            "server_version": __version__,
            "capabilities": engine_capabilities(self.config),
            "daemon": {
                "pid": os.getpid(),
                "started_at": self._started_at,
                "socket": str(self.endpoint),
                "event_seq": self.service.last_seq,
                "platform": platform.system().lower(),
            },
        }
        if session is not None:
            result["client"] = {
                "id": session.client_id,
                "subscribed": session.subscribed,
            }
        return result

    def _status_result(self) -> dict[str, Any]:
        result = self._hello_result()
        result["queue_count"] = len(self.service.queue_list())
        result["history"] = self.service.history_stats()
        result["shutdown_requested"] = self.shutdown_requested
        return result

    def serve_forever(self) -> None:
        """Run the daemon until shutdown is requested or an error occurs."""
        self._unsubscribe = self.service.add_listener(self._on_event)
        try:
            self.service.start()
        except Exception:
            if self._unsubscribe is not None:
                self._unsubscribe()
                self._unsubscribe = None
            self._started_event.set()
            raise
        try:
            self._server = create_server(self.endpoint)
        except Exception:
            self.service.close()
            if self._unsubscribe is not None:
                self._unsubscribe()
                self._unsubscribe = None
            self._started_event.set()
            raise
        self._started_event.set()
        self.logger.info(
            "daemon listening on %s (pid=%s, protocol=v%s, engine=%s)",
            self.endpoint,
            os.getpid(),
            PROTOCOL_VERSION,
            __version__,
        )
        try:
            while not self._shutdown_event.is_set():
                try:
                    stream = self._server.accept(timeout=0.25)
                except (OSError, ValueError):
                    if self._shutdown_event.is_set():
                        break
                    continue
                if stream is None:
                    continue
                with self._clients_lock:
                    if len(self._clients) >= self.max_clients:
                        full = True
                    else:
                        full = False
                        session = ClientSession(
                            stream,
                            max_events=self.max_events,
                            logger=self.logger,
                        )
                        self._clients.add(session)
                if full:
                    with contextlib.suppress(Exception):
                        stream.write_line(
                            encode_message(
                                error_response(
                                    None,
                                    EngineError(
                                        "Too many concurrent clients",
                                        code="busy",
                                        reason="busy",
                                        hint=f"Maximum is {self.max_clients} clients.",
                                    ),
                                )
                            ),
                            timeout=2.0,
                        )
                        stream.close()
                    continue
                thread = threading.Thread(
                    target=self._client_loop,
                    args=(session,),
                    name="yoink-client",
                    daemon=True,
                )
                thread.start()
        except KeyboardInterrupt:  # pragma: no cover - signal path
            self.logger.info("daemon interrupted")
        finally:
            self._shutdown_event.set()
            with contextlib.suppress(Exception):
                self._server.close()
            with self._clients_lock:
                clients = list(self._clients)
            for session in clients:
                session.close()
            with self._clients_lock:
                self._clients.clear()
            self.service.close()
            if self._unsubscribe is not None:
                self._unsubscribe()
                self._unsubscribe = None
            self.logger.info("daemon stopped")

    def start_background(self, *, timeout: float = 5.0) -> None:
        """Start :meth:`serve_forever` in a background thread (tests/tools)."""
        self._started_event.clear()
        self._start_error = None
        self._serve_thread = threading.Thread(
            target=self._run_background,
            name="yoink-daemon",
            daemon=True,
        )
        self._serve_thread.start()
        if not self._started_event.wait(timeout=max(0.1, timeout)):
            raise RuntimeError("timed out waiting for the daemon to start")
        if self._start_error is not None:
            raise self._start_error

    def _run_background(self) -> None:
        try:
            self.serve_forever()
        except BaseException as exc:  # noqa: BLE001 - surfaced to start_background
            self._start_error = exc
            self._started_event.set()
            self.logger.exception("daemon background thread crashed")

    def stop(self, *, timeout: float = 10.0) -> None:
        self.request_shutdown()
        thread = self._serve_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        elif self.service.started:
            self.service.close()

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def _on_event(self, seq: int, event: str, data: dict[str, Any]) -> None:
        envelope = event_envelope(event, data, seq=seq)
        with self._clients_lock:
            clients = list(self._clients)
        for session in clients:
            if session.subscribed:
                session.enqueue_event(envelope)

    # ------------------------------------------------------------------
    # Client request loop
    # ------------------------------------------------------------------

    def _dispatch(self, method: str, params: dict[str, Any]) -> Any:
        service = self.service
        if method == "hello":
            return None  # handled by handshake
        if method == "daemon.status":
            return self._status_result()
        if method == "daemon.shutdown":
            return {"shutting_down": True}
        if method == "snapshot":
            return service.snapshot()
        if method == "probe":
            return service.probe(
                params["url"],
                playlist=params.get("playlist", False),
                playlist_items=params.get("playlist_items"),
            )
        if method == "queue.enqueue":
            return service.enqueue(
                params["url"],
                mode=params.get("mode"),
                preset=params.get("preset"),
                title=params.get("title"),
                section=params.get("section"),
            )
        if method == "queue.list":
            return {"items": service.queue_list()}
        if method == "queue.get":
            return service.queue_get(params["id"])
        if method == "item.pause":
            return service.pause_item(params["id"])
        if method == "item.resume":
            return service.resume_item(params["id"])
        if method == "item.cancel":
            return service.cancel_item(params["id"])
        if method == "item.retry":
            return service.retry_item(params["id"])
        if method == "item.remove":
            return service.remove_item(params["id"])
        if method == "history.list":
            return {
                "items": service.history_list(
                    params.get("query", ""),
                    limit=params.get("limit", 100),
                    offset=params.get("offset", 0),
                    status=params.get("status"),
                ),
                "limit": params.get("limit", 100),
                "offset": params.get("offset", 0),
            }
        if method == "history.get":
            return service.history_get(params["id"])
        if method == "history.stats":
            return {"stats": service.history_stats()}
        raise EngineError(
            f"Unknown method {method!r}",
            code="method_not_found",
            reason="method_not_found",
        )

    def _client_loop(self, session: ClientSession) -> None:
        last_activity = time.monotonic()
        try:
            while not self._shutdown_event.is_set() and not session.closed:
                if time.monotonic() - last_activity > self.idle_timeout:
                    self.logger.info("closing idle client %s", session.client_id or "-")
                    break
                try:
                    line = session.stream.readline(MAX_LINE_BYTES, timeout=0.5)
                except TimeoutError:
                    continue
                except LineTooLong:
                    session.send(
                        error_response(
                            None,
                            EngineError(
                                f"Message exceeds {MAX_LINE_BYTES} bytes",
                                code="message_too_large",
                                reason="invalid_request",
                            ),
                        )
                    )
                    break
                except OSError:
                    break
                if line is None:
                    break
                if not line.strip():
                    continue
                last_activity = time.monotonic()
                try:
                    raw = parse_line(line)
                except EngineError as exc:
                    session.send(error_response(None, exc))
                    continue
                request_id = extract_request_id(raw)
                try:
                    request = validate_request(raw)
                except EngineError as exc:
                    session.send(error_response(request_id, exc))
                    if exc.code == "unsupported_version" or exc.reason == "unsupported_version":
                        break
                    continue
                method = request["method"]
                params = request["params"]
                if method != "hello" and not session.handshaken:
                    session.send(
                        error_response(
                            request["id"],
                            EngineError(
                                "Send a 'hello' request before other commands",
                                code="handshake_required",
                                reason="handshake_required",
                                hint="Call hello to negotiate protocol version.",
                            ),
                        )
                    )
                    continue
                if method == "hello":
                    session.client_id = params.get("client_id") or ""
                    session.subscribed = bool(params.get("subscribe", True))
                    session.handshaken = True
                    session.send(ok_response(request["id"], self._hello_result(session)))
                    continue
                try:
                    result = self._dispatch(method, params)
                except BaseException as exc:  # noqa: BLE001 - isolate client request
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    if not isinstance(exc, (EngineError, DownloadError)):
                        self.logger.exception(
                            "internal error handling %s: %s",
                            method,
                            redact_text(str(exc)),
                        )
                    response = error_response(request["id"], exc)
                    session.send(response)
                    continue
                session.send(ok_response(request["id"], result))
                if method == "daemon.shutdown":
                    self.request_shutdown()
                    break
        finally:
            with self._clients_lock:
                self._clients.discard(session)
            session.close()


__all__ = ["ClientSession", "EngineDaemon"]
