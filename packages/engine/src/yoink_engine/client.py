"""Python client SDK for the Yoink engine.

Two transports implement one shared interface:

* :class:`EmbeddedEngineClient` runs an :class:`EngineService` in-process.
* :class:`RemoteEngineClient` connects to ``yoink serve`` over local IPC.

Both expose typed command methods, event listeners with wait helpers, error
taxonomy (:class:`EngineError`), and hello/status/snapshot queries.  The same
client surface is used by the engine CLI, tests, and future desktop GUI.
"""

from __future__ import annotations

import contextlib
import json
import logging
import queue
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from yoink_engine import __version__
from yoink_engine.config import AppConfig, load_config
from yoink_engine.errors import EngineError
from yoink_engine.ipc import connect_stream, default_socket_path
from yoink_engine.log import get_logger
from yoink_engine.protocol import (
    MAX_LINE_BYTES,
    PROTOCOL_VERSION,
    encode_message,
    event_envelope,
    validate_params,
    validate_request,
)
from yoink_engine.service import EngineService, engine_capabilities

EventListener = Callable[[dict[str, Any]], None]
DisconnectListener = Callable[[], None]


class EngineClient:
    """Shared command/event surface for embedded and remote engine clients."""

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        self.logger = logger or get_logger("client")
        self._listeners: list[EventListener] = []
        self._disconnect_listeners: list[DisconnectListener] = []
        self._listeners_lock = threading.RLock()
        self._event_cond = threading.Condition(self._listeners_lock)
        self._recent_events: list[dict[str, Any]] = []
        self._event_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._event_thread: threading.Thread | None = None
        self._ensure_event_thread()

    def _ensure_event_thread(self) -> None:
        """Start the event dispatcher lazily so clients can be restarted."""
        with self._listeners_lock:
            if self._event_thread is not None and self._event_thread.is_alive():
                return
            event_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
            self._event_queue = event_queue
            thread = threading.Thread(
                target=self._event_loop,
                args=(event_queue,),
                name="yoink-client-events",
                daemon=True,
            )
            self._event_thread = thread
        thread.start()

    # -- abstract transport -------------------------------------------------

    def start(self) -> dict[str, Any]:
        raise NotImplementedError

    def close(self) -> None:
        with self._listeners_lock:
            self._event_queue.put(None)
            thread = self._event_thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=1.0)

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        raise NotImplementedError

    # -- event plumbing -----------------------------------------------------

    def _dispatch_event(self, envelope: dict[str, Any]) -> None:
        self._event_queue.put(envelope)

    def _event_loop(self, event_queue: queue.Queue[dict[str, Any] | None] | None = None) -> None:
        source = event_queue if event_queue is not None else self._event_queue
        while True:
            envelope = source.get()
            if envelope is None:
                return
            with self._listeners_lock:
                self._recent_events.append(envelope)
                if len(self._recent_events) > 100:
                    del self._recent_events[: len(self._recent_events) - 100]
                callbacks = list(self._listeners)
                self._event_cond.notify_all()
            for callback in callbacks:
                try:
                    callback(envelope)
                except Exception:
                    self.logger.exception("event listener failed")

    def add_event_listener(self, callback: EventListener) -> Callable[[], None]:
        with self._listeners_lock:
            self._listeners.append(callback)

        def _remove() -> None:
            with self._listeners_lock, contextlib.suppress(ValueError):
                self._listeners.remove(callback)

        return _remove

    def add_disconnect_listener(self, callback: DisconnectListener) -> Callable[[], None]:
        with self._listeners_lock:
            self._disconnect_listeners.append(callback)

        def _remove() -> None:
            with self._listeners_lock, contextlib.suppress(ValueError):
                self._disconnect_listeners.remove(callback)

        return _remove

    def _notify_disconnect(self) -> None:
        with self._listeners_lock:
            callbacks = list(self._disconnect_listeners)
        for callback in callbacks:
            try:
                callback()
            except Exception:
                self.logger.exception("disconnect listener failed")

    def wait_for_event(
        self,
        predicate: Callable[[dict[str, Any]], bool] | None = None,
        *,
        timeout: float = 5.0,
    ) -> dict[str, Any] | None:
        """Wait until a subscribed event matches ``predicate``.

        Events are dispatched on a separate thread; waiting here never blocks
        the network reader or the engine worker.
        """
        deadline = time.monotonic() + timeout
        with self._listeners_lock:
            for envelope in self._recent_events:
                if predicate is None or predicate(envelope):
                    return envelope
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._event_cond.wait(timeout=remaining)
                for envelope in self._recent_events:
                    if predicate is None or predicate(envelope):
                        return envelope

    def wait_for_item(
        self,
        item_id: str,
        *,
        statuses: Iterable[str] = ("done", "failed", "cancelled", "interrupted"),
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Wait for a terminal item event (or poll the snapshot as a fallback).

        Events that predate this wait are ignored so a retried item cannot
        immediately satisfy a wait with its previous terminal event.
        """
        wanted = set(statuses)
        deadline = time.monotonic() + max(0.0, timeout)
        baseline_seq = 0
        current: dict[str, Any] | None = None
        try:
            snapshot = self.snapshot()
            seq_value = snapshot.get("event_seq")
            if isinstance(seq_value, int) and not isinstance(seq_value, bool):
                baseline_seq = seq_value
            for queued in snapshot.get("queue", []):
                if isinstance(queued, dict) and queued.get("id") == item_id:
                    current = queued
                    break
        except EngineError:
            pass
        try:
            if current is None:
                current = self.queue_get(item_id)
        except EngineError:
            current = None
        if current is not None and current.get("status") in wanted:
            with self._listeners_lock:
                for envelope in reversed(self._recent_events):
                    data = envelope.get("data") or {}
                    seq = envelope.get("seq")
                    if (
                        isinstance(data, dict)
                        and data.get("id") == item_id
                        and envelope.get("event") in ("done", "failed", "cancelled")
                        and data.get("status") == current.get("status")
                        and (not isinstance(seq, int) or seq > baseline_seq)
                    ):
                        return data
            return current
        if current is None:
            raise EngineError(
                f"No queue item with id {item_id!r}",
                code="not_found",
                reason="not_found",
            )

        def _matches(envelope: dict[str, Any]) -> bool:
            data = envelope.get("data") or {}
            seq = envelope.get("seq")
            if isinstance(seq, int) and seq <= baseline_seq:
                return False
            return (
                isinstance(data, dict)
                and data.get("id") == item_id
                and envelope.get("event") in ("done", "failed", "cancelled")
                and data.get("status") in wanted
            )

        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            found = self.wait_for_event(_matches, timeout=min(max(remaining, 0.0), 0.25))
            if found is not None:
                return found["data"]
            try:
                item = self.queue_get(item_id)
            except EngineError:
                break
            if item.get("status") in wanted:
                with self._listeners_lock:
                    for envelope in reversed(self._recent_events):
                        data = envelope.get("data") or {}
                        seq = envelope.get("seq")
                        if (
                            isinstance(data, dict)
                            and data.get("id") == item_id
                            and envelope.get("event") in ("done", "failed", "cancelled")
                            and data.get("status") == item.get("status")
                            and (not isinstance(seq, int) or seq > baseline_seq)
                        ):
                            return data
                return item
        raise EngineError(
            f"Timed out waiting for queue item {item_id!r}",
            code="timeout",
            reason="timeout",
        )

    # -- typed command surface ---------------------------------------------

    def hello(self) -> dict[str, Any]:
        return self.call("hello", {"client_id": "sdk", "subscribe": True})

    def status(self) -> dict[str, Any]:
        return self.call("daemon.status", {})

    def snapshot(self) -> dict[str, Any]:
        return self.call("snapshot", {})

    def probe(
        self,
        url: str,
        *,
        playlist: bool = False,
        playlist_items: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"url": url}
        if playlist:
            params["playlist"] = True
        if playlist_items is not None:
            params["playlist_items"] = playlist_items
        return self.call("probe", params)

    def enqueue(
        self,
        url: str,
        *,
        mode: str | None = None,
        preset: str | None = None,
        title: str | None = None,
        section: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"url": url}
        if mode is not None:
            params["mode"] = mode
        if preset is not None:
            params["preset"] = preset
        if title is not None:
            params["title"] = title
        if section is not None:
            params["section"] = section
        return self.call("queue.enqueue", params)

    def queue_list(self) -> list[dict[str, Any]]:
        result = self.call("queue.list", {})
        return list(result.get("items", []))

    def queue_get(self, item_id: str) -> dict[str, Any]:
        return self.call("queue.get", {"id": item_id})

    def pause(self, item_id: str) -> dict[str, Any]:
        return self.call("item.pause", {"id": item_id})

    def resume(self, item_id: str) -> dict[str, Any]:
        return self.call("item.resume", {"id": item_id})

    def cancel(self, item_id: str) -> dict[str, Any]:
        return self.call("item.cancel", {"id": item_id})

    def retry(self, item_id: str) -> dict[str, Any]:
        return self.call("item.retry", {"id": item_id})

    def remove(self, item_id: str) -> dict[str, Any]:
        return self.call("item.remove", {"id": item_id})

    def history_list(
        self,
        *,
        query: str = "",
        limit: int = 100,
        offset: int = 0,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"query": query, "limit": limit, "offset": offset}
        if status is not None:
            params["status"] = status
        result = self.call("history.list", params)
        return list(result.get("items", []))

    def history_get(self, record_id: int) -> dict[str, Any]:
        return self.call("history.get", {"id": record_id})

    def history_stats(self) -> dict[str, Any]:
        result = self.call("history.stats", {})
        return dict(result.get("stats", {}))

    def shutdown_daemon(self) -> dict[str, Any]:
        return self.call("daemon.shutdown", {})

    def resync(self) -> dict[str, Any]:
        """Re-read the consistent queue/history snapshot after a reconnect."""
        snapshot = self.snapshot()
        return {
            "snapshot": snapshot,
            "history": self.history_list(limit=100),
            "stats": self.history_stats(),
        }

    def __enter__(self) -> EngineClient:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class EmbeddedEngineClient(EngineClient):
    """In-process client backed by :class:`EngineService`."""

    def __init__(
        self,
        config: AppConfig | None = None,
        *,
        service: EngineService | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(logger=logger)
        self.config = config or (service.config if service is not None else load_config())
        if service is not None:
            self.service = service
            self._owns_service = False
        else:
            self.service = EngineService(self.config, logger=self.logger)
            self._owns_service = True
        self._unsubscribe: Callable[[], None] | None = None

    def start(self) -> dict[str, Any]:
        self._ensure_event_thread()
        self.service.start()
        if self._unsubscribe is None:
            self._unsubscribe = self.service.add_listener(
                lambda seq, event, data: self._dispatch_event(event_envelope(event, data, seq=seq))
            )
        result: dict[str, Any] = {
            "protocol_version": PROTOCOL_VERSION,
            "engine_version": __version__,
            "server_version": __version__,
            "capabilities": engine_capabilities(self.config),
            "transport": "embedded",
            "daemon": {
                "started_at": "in-process",
                "event_seq": self.service.last_seq,
            },
        }
        self._hello = result
        return result

    def close(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        if self._owns_service:
            self.service.close()
        super().close()

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if method != "hello" and not self.service.started:
            raise EngineError(
                "Embedded client is not started",
                code="invalid_state",
                reason="invalid_state",
                hint="Call start() or use the client as a context manager.",
            )
        request = {
            "v": PROTOCOL_VERSION,
            "id": uuid.uuid4().hex,
            "method": method,
            "params": params or {},
        }
        validated = validate_request(request)
        method = validated["method"]
        clean = validated["params"]
        service = self.service
        if method == "hello":
            return self.start()
        if method == "daemon.status":
            return {
                **self.start(),
                "daemon": {
                    "started_at": "in-process",
                    "event_seq": service.last_seq,
                },
                "queue_count": len(service.queue_list()),
                "history": service.history_stats(),
                "shutdown_requested": False,
            }
        if method == "daemon.shutdown":
            service.shutdown()
            return {"shutting_down": True}
        if method == "snapshot":
            return service.snapshot()
        if method == "probe":
            return service.probe(
                clean["url"],
                playlist=clean.get("playlist", False),
                playlist_items=clean.get("playlist_items"),
            )
        if method == "queue.enqueue":
            return service.enqueue(
                clean["url"],
                mode=clean.get("mode"),
                preset=clean.get("preset"),
                title=clean.get("title"),
                section=clean.get("section"),
            )
        if method == "queue.list":
            return {"items": service.queue_list()}
        if method == "queue.get":
            return service.queue_get(clean["id"])
        if method == "item.pause":
            return service.pause_item(clean["id"])
        if method == "item.resume":
            return service.resume_item(clean["id"])
        if method == "item.cancel":
            return service.cancel_item(clean["id"])
        if method == "item.retry":
            return service.retry_item(clean["id"])
        if method == "item.remove":
            return service.remove_item(clean["id"])
        if method == "history.list":
            return {
                "items": service.history_list(
                    clean.get("query", ""),
                    limit=clean.get("limit", 100),
                    offset=clean.get("offset", 0),
                    status=clean.get("status"),
                ),
                "limit": clean.get("limit", 100),
                "offset": clean.get("offset", 0),
            }
        if method == "history.get":
            return service.history_get(clean["id"])
        if method == "history.stats":
            return {"stats": service.history_stats()}
        raise EngineError(
            f"Unknown method {method!r}",
            code="method_not_found",
            reason="method_not_found",
        )


class RemoteEngineClient(EngineClient):
    """Client for a running ``yoink serve`` daemon over local IPC."""

    def __init__(
        self,
        socket_path: str | Path | None = None,
        *,
        config: AppConfig | None = None,
        timeout: float = 300.0,
        connect_timeout: float | None = None,
        client_id: str = "sdk",
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(logger=logger)
        self.config = config or load_config()
        self.socket_path = default_socket_path(self.config, socket_path)
        self.timeout = timeout
        self.connect_timeout = connect_timeout
        self.client_id = client_id
        self._stream: Any = None
        self._reader: threading.Thread | None = None
        self._write_lock = threading.Lock()
        self._pending: dict[str, tuple[threading.Event, dict[str, Any]]] = {}
        self._pending_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._closed = False
        self._started = False
        self._connection_id = 0
        self._disconnect_notified = True
        self._hello: dict[str, Any] = {}

    def start(self) -> dict[str, Any]:
        with self._state_lock:
            if self._started and not self._closed:
                return self._hello
        self._ensure_event_thread()
        connect_timeout = (
            min(5.0, self.timeout) if self.connect_timeout is None else self.connect_timeout
        )
        try:
            stream = connect_stream(self.socket_path, timeout=connect_timeout)
        except (ConnectionError, OSError) as exc:
            raise EngineError(
                f"Yoink daemon is not running at {self.socket_path}",
                code="daemon_unavailable",
                reason="daemon_unavailable",
                hint="Start the daemon with 'yoink serve' (or check --socket).",
                action="Run 'yoink status' after starting the daemon.",
            ) from exc
        with self._state_lock:
            self._connection_id += 1
            connection_id = self._connection_id
            self._closed = False
            self._started = False
            self._disconnect_notified = False
            self._stream = stream
            reader = threading.Thread(
                target=self._reader_loop,
                args=(connection_id,),
                name="yoink-client-reader",
                daemon=True,
            )
            self._reader = reader
        reader.start()
        try:
            hello = self.call(
                "hello",
                {"client_id": self.client_id, "subscribe": True},
            )
        except Exception:
            self.close()
            raise
        if hello.get("protocol_version") != PROTOCOL_VERSION:
            self.close()
            raise EngineError(
                f"Unsupported daemon protocol version {hello.get('protocol_version')!r}",
                code="unsupported_version",
                reason="unsupported_version",
                hint=f"This client speaks protocol v{PROTOCOL_VERSION}.",
            )
        self._hello = hello
        with self._state_lock:
            if self._connection_id == connection_id and self._stream is stream:
                self._started = True
        return hello

    @property
    def hello_info(self) -> dict[str, Any]:
        return dict(self._hello)

    def _fail_pending(self) -> None:
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for event, holder in pending:
            holder["error"] = EngineError(
                "Connection to Yoink daemon was closed",
                code="connection_closed",
                reason="connection_closed",
            )
            event.set()

    def _maybe_notify_disconnect(self) -> None:
        with self._state_lock:
            if self._disconnect_notified:
                return
            self._disconnect_notified = True
        self._notify_disconnect()

    def _drop_connection(self, *, notify: bool = True) -> None:
        with self._state_lock:
            was_started = self._started
            self._closed = True
            self._started = False
            stream = self._stream
            self._stream = None
            reader = self._reader
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.close()
        self._fail_pending()
        if reader is not None and reader.is_alive() and threading.current_thread() is not reader:
            reader.join(timeout=1.0)
        if notify and was_started:
            self._maybe_notify_disconnect()

    def close(self) -> None:
        if self._closed:
            super().close()
            return
        self._drop_connection()
        super().close()

    def reconnect(self) -> dict[str, Any]:
        """Drop the IPC connection and perform a fresh handshake/resync."""
        self._drop_connection()
        with self._state_lock:
            self._closed = False
            self._started = False
        hello = self.start()
        self.resync()
        return hello

    def _reader_loop(self, connection_id: int | None = None) -> None:
        try:
            while not self._closed and self._stream is not None:
                try:
                    line = self._stream.readline(MAX_LINE_BYTES)
                except Exception:
                    break
                if line is None:
                    break
                if not line.strip():
                    continue
                try:
                    message = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    self.logger.warning("daemon sent malformed JSON; ignoring line")
                    continue
                if not isinstance(message, dict):
                    continue
                if "event" in message and "id" not in message:
                    self._dispatch_event(message)
                    continue
                request_id = message.get("id")
                if not isinstance(request_id, str):
                    continue
                with self._pending_lock:
                    pending = self._pending.pop(request_id, None)
                if pending is not None:
                    event, holder = pending
                    holder["message"] = message
                    event.set()
        finally:
            with self._state_lock:
                current = connection_id is None or connection_id == self._connection_id
                was_started = self._started if current else False
                stream = self._stream if current else None
                if current:
                    self._closed = True
                    self._started = False
                    self._stream = None
            if current:
                if stream is not None:
                    with contextlib.suppress(Exception):
                        stream.close()
                self._fail_pending()
                if was_started:
                    self._maybe_notify_disconnect()

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        with self._state_lock:
            stream = self._stream
            closed = self._closed
        if stream is None or closed:
            raise EngineError(
                "Remote client is not connected",
                code="daemon_unavailable",
                reason="daemon_unavailable",
                hint="Call start() and ensure 'yoink serve' is running.",
            )
        clean_params = dict(params or {})
        if method != "hello":
            clean_params = validate_params(method, clean_params)
        request_id = uuid.uuid4().hex
        envelope = {
            "v": PROTOCOL_VERSION,
            "id": request_id,
            "method": method,
            "params": clean_params,
        }
        event = threading.Event()
        holder: dict[str, Any] = {}
        with self._pending_lock:
            self._pending[request_id] = (event, holder)
        try:
            with self._write_lock:
                stream.write_line(encode_message(envelope), timeout=self.timeout)
        except Exception as exc:
            with self._pending_lock:
                self._pending.pop(request_id, None)
            self._drop_connection()
            raise EngineError(
                f"Failed to send request to Yoink daemon: {exc}",
                code="connection_closed",
                reason="connection_closed",
            ) from exc
        if not event.wait(timeout=self.timeout):
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise EngineError(
                f"Timed out after {self.timeout:g}s waiting for {method}",
                code="timeout",
                reason="timeout",
            )
        if "error" in holder:
            raise holder["error"]
        message = holder.get("message") or {}
        if not message.get("ok"):
            error = message.get("error") or {}
            raise EngineError(
                str(error.get("message") or "Daemon request failed"),
                code=str(error.get("code") or "engine_error"),
                reason=str(error.get("reason") or error.get("code") or "engine_error"),
                hint=str(error.get("hint") or ""),
                action=str(error.get("action") or ""),
            )
        return message.get("result")


__all__ = [
    "EmbeddedEngineClient",
    "EngineClient",
    "EventListener",
    "RemoteEngineClient",
]
