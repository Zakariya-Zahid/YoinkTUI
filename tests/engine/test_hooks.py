"""Completion hook tests: argv templates, retries, webhooks, isolation."""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from engine_test_helpers import make_config, make_media_info
from yoink_engine.hooks import HookResult, expand_command, run_hooks, schedule_hooks
from yoink_engine.queue import QueueStore
from yoink_engine.service import EngineService
from yoink_engine.ytdlp import ProgressEvent


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(self.format(record))


def _logger() -> tuple[logging.Logger, _Capture]:
    logger = logging.getLogger("yoink.test_hooks")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.handlers.clear()
    capture = _Capture()
    capture.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger.addHandler(capture)
    return logger, capture


def _q(value: str) -> str:
    return '"' + value.replace('"', '\\"') + '"'


def _write_script(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "hook_script.py"
    script.write_text(body, encoding="utf-8")
    return script


@pytest.fixture(autouse=True)
def _clean_logger() -> Any:
    logger = logging.getLogger("yoink.test_hooks")
    yield
    logger.handlers.clear()


# ---------------------------------------------------------------------------
# Template expansion
# ---------------------------------------------------------------------------


def test_expand_command_preserves_argument_boundaries() -> None:
    context = {
        "event": "done",
        "id": "abc",
        "url": "https://example.com/v",
        "title": "Hello 'world' with spaces\nand lines",
        "path": "/tmp/a b.mp4",
        "error": "",
        "reason": "",
        "status": "done",
        "uploader": "Channel",
    }
    argv = expand_command('echo "{title}" "{path}" {event} {status}', context)
    assert argv == [
        "echo",
        "Hello 'world' with spaces\nand lines",
        "/tmp/a b.mp4",
        "done",
        "done",
    ]
    # Items are never re-parsed by a shell; metacharacters stay literal.
    injection = dict(context, title="$(touch /tmp/pwned); echo hi")
    assert expand_command("{title}", injection) == ["$(touch /tmp/pwned); echo hi"]


def test_expand_command_rejects_unknown_placeholders_and_bad_quoting() -> None:
    context = {"event": "done"}
    with pytest.raises(ValueError) as excinfo:
        expand_command("echo {missing}", context)
    assert "invalid hook placeholder" in str(excinfo.value)
    with pytest.raises(ValueError) as excinfo:
        expand_command('echo "unterminated', context)
    assert "invalid command template quoting" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Command hooks
# ---------------------------------------------------------------------------


def test_run_hooks_command_success_and_environment(tmp_path: Path) -> None:
    output = tmp_path / "hook-output.json"
    script = _write_script(
        tmp_path,
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "Path(sys.argv[1]).write_text(json.dumps({\n"
        "  'argv': sys.argv[2:],\n"
        "  'env_event': os.environ.get('YOINK_HOOK_EVENT'),\n"
        "  'env_id': os.environ.get('YOINK_ITEM_ID'),\n"
        "  'env_url': os.environ.get('YOINK_ITEM_URL'),\n"
        "  'env_title': os.environ.get('YOINK_ITEM_TITLE'),\n"
        "  'env_path': os.environ.get('YOINK_ITEM_PATH'),\n"
        "  'env_status': os.environ.get('YOINK_ITEM_STATUS'),\n"
        "  'env_uploader': os.environ.get('YOINK_ITEM_UPLOADER'),\n"
        "}), encoding='utf-8')\n",
    )
    config = make_config(tmp_path)
    config.hook_commands = [
        " ".join(
            [
                _q(sys.executable),
                _q(str(script)),
                _q(str(output)),
                '"{event}"',
                '"{id}"',
                '"{title}"',
                '"{path}"',
                '"{status}"',
                '"{uploader}"',
            ]
        )
    ]
    config.hook_timeout = 5.0
    logger, capture = _logger()
    result = run_hooks(
        config,
        "done",
        {
            "id": "item123",
            "url": "https://example.com/watch?v=abc",
            "title": 'My "spaced" Title',
            "output_path": "/tmp/a b.mp4",
            "status": "done",
            "uploader": "Test Uploader",
        },
        logger=logger,
    )
    assert result == [HookResult("command", result[0].target, True)]
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["argv"] == [
        "done",
        "item123",
        'My "spaced" Title',
        "/tmp/a b.mp4",
        "done",
        "Test Uploader",
    ]
    assert payload["env_event"] == "done"
    assert payload["env_id"] == "item123"
    assert payload["env_url"] == "https://example.com/watch?v=abc"
    assert payload["env_title"] == 'My "spaced" Title'
    assert payload["env_path"] == "/tmp/a b.mp4"
    assert payload["env_status"] == "done"
    assert payload["env_uploader"] == "Test Uploader"
    assert not any("WARNING" in message for message in capture.messages)


def test_run_hooks_command_failures_are_redacted_and_isolated(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    config.hook_timeout = 5.0
    config.hook_commands = [
        "definitely-missing-command-xyz token=supersecret",
        "echo {unknown_placeholder} password=supersecret",
        'echo "unterminated password=supersecret',
        "   ",
    ]
    logger, capture = _logger()
    results = run_hooks(config, "done", {"id": "x", "title": "X"}, logger=logger)
    assert len(results) == 4
    assert all(not result.ok for result in results)
    assert all(result.kind == "command" for result in results)
    joined = "\n".join(capture.messages)
    assert "supersecret" not in joined
    assert "[redacted]" in joined
    assert any("could not run" in message for message in capture.messages)
    assert any("invalid hook placeholder" in message for message in capture.messages)
    assert any("invalid command template quoting" in message for message in capture.messages)
    assert any("hook command is empty" in message for message in capture.messages)

    failing = _write_script(
        tmp_path,
        "import sys\nsys.stderr.write('boom password=supersecret\\n')\nsys.exit(3)\n",
    )
    config.hook_commands = [_q(sys.executable) + " " + _q(str(failing))]
    results = run_hooks(config, "failed", {"id": "y"}, logger=logger)
    assert len(results) == 1
    assert results[0].ok is False
    assert "exited with 3" in results[0].error
    assert "supersecret" not in results[0].error
    assert "[redacted]" in results[0].error

    slow = _write_script(tmp_path, "import time\ntime.sleep(2)\n")
    config.hook_timeout = 0.5
    config.hook_commands = [_q(sys.executable) + " " + _q(str(slow))]
    results = run_hooks(config, "done", {"id": "z"}, logger=logger)
    assert len(results) == 1
    assert results[0].ok is False
    assert "timed out" in results[0].error


def test_run_hooks_retries_and_eventual_success(tmp_path: Path) -> None:
    counter = tmp_path / "count.txt"
    flaky = _write_script(
        tmp_path,
        "import sys\nfrom pathlib import Path\n"
        "p = Path(sys.argv[1])\n"
        "count = int(p.read_text()) if p.exists() else 0\n"
        "count += 1\np.write_text(str(count))\n"
        "sys.exit(0 if count >= 2 else 1)\n",
    )
    config = make_config(tmp_path)
    config.hook_timeout = 5.0
    config.hook_commands = [_q(sys.executable) + " " + _q(str(flaky)) + " " + _q(str(counter))]
    logger, _capture = _logger()
    results = run_hooks(config, "done", {"id": "r"}, logger=logger, retries=1)
    assert len(results) == 1
    assert results[0].ok is True
    assert counter.read_text(encoding="utf-8") == "2"

    always_fail = _write_script(tmp_path, "import sys\nsys.exit(1)\n")
    config.hook_commands = [_q(sys.executable) + " " + _q(str(always_fail))]
    results = run_hooks(config, "done", {"id": "r"}, logger=logger, retries=2)
    assert len(results) == 1
    assert results[0].ok is False
    assert results[0].error.count("exited with 1") == 1


# ---------------------------------------------------------------------------
# Webhook hooks
# ---------------------------------------------------------------------------


class _WebhookHandler(BaseHTTPRequestHandler):
    received: list[dict[str, Any]] = []

    def do_POST(self) -> None:  # noqa: N802 - stdlib naming
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        type(self).received.append(
            {
                "path": self.path,
                "content_type": self.headers.get("Content-Type"),
                "user_agent": self.headers.get("User-Agent"),
                "body": json.loads(body.decode("utf-8")),
            }
        )
        request_path = self.path.split("?", 1)[0]
        self.send_response(500 if request_path.startswith("/fail") else 204)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return None


def test_run_hooks_webhook_success_and_http_failure(tmp_path: Path) -> None:
    _WebhookHandler.received = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _WebhookHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    base = f"http://{host}:{port}"
    config = make_config(tmp_path)
    config.hook_timeout = 5.0
    logger, capture = _logger()
    try:
        config.hook_webhook_url = f"{base}/hook?token=supersecret"
        results = run_hooks(
            config,
            "done",
            {
                "id": "item-1",
                "url": "https://example.com/watch?v=abc&token=urlsecret",
                "title": "Webhook Title",
                "uploader": "Uploader",
                "status": "done",
                "output_path": "/tmp/out.mp4",
            },
            logger=logger,
        )
        assert len(results) == 1
        assert results[0].kind == "webhook"
        assert results[0].ok is True
        assert "supersecret" not in results[0].target
        assert "[redacted]" in results[0].target
        assert len(_WebhookHandler.received) == 1
        request = _WebhookHandler.received[0]
        assert request["path"] == "/hook?token=supersecret"
        assert request["content_type"] == "application/json"
        assert request["user_agent"] == "yoink-engine"
        body = request["body"]
        assert body["event"] == "done"
        assert body["item"]["id"] == "item-1"
        assert body["item"]["status"] == "done"
        assert body["item"]["output_path"] == "/tmp/out.mp4"
        assert isinstance(body["timestamp"], float)

        config.hook_webhook_url = f"{base}/fail?token=supersecret"
        results = run_hooks(config, "failed", {"id": "item-2"}, logger=logger)
        assert len(results) == 1
        assert results[0].ok is False
        assert "500" in results[0].error
        assert "supersecret" not in results[0].error
        assert "[redacted]" in results[0].error

        config.hook_webhook_url = "not-a-valid-url"
        results = run_hooks(config, "done", {"id": "item-3"}, logger=logger)
        assert len(results) == 1
        assert results[0].ok is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    # A closed port produces a failure result and never raises.
    config.hook_webhook_url = f"{base}/hook"
    config.hook_retries = 1
    results = run_hooks(config, "done", {"id": "item-4"}, logger=logger, retries=0)
    assert len(results) == 1
    assert results[0].ok is False
    assert "webhook failed" in results[0].error
    assert any("webhook failed" in message for message in capture.messages)


# ---------------------------------------------------------------------------
# Scheduling and service integration
# ---------------------------------------------------------------------------


def test_schedule_hooks_only_runs_when_configured(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    assert schedule_hooks(config, "done", {"id": "x"}) is None

    marker = tmp_path / "marker.txt"
    script = _write_script(
        tmp_path, "import sys\nfrom pathlib import Path\nPath(sys.argv[1]).write_text('ran')\n"
    )
    config.hook_commands = [_q(sys.executable) + " " + _q(str(script)) + " " + _q(str(marker))]
    thread = schedule_hooks(config, "done", {"id": "x", "title": "X"})
    assert thread is not None
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert marker.read_text(encoding="utf-8") == "ran"


def test_service_runs_hooks_without_blocking_or_changing_status(tmp_path: Path) -> None:
    marker = tmp_path / "service-hook.json"
    script = _write_script(
        tmp_path,
        "import json, os, sys\nfrom pathlib import Path\n"
        "Path(sys.argv[1]).write_text(json.dumps({\n"
        " 'event': os.environ.get('YOINK_HOOK_EVENT'),\n"
        " 'title': os.environ.get('YOINK_ITEM_TITLE'),\n"
        " 'status': os.environ.get('YOINK_ITEM_STATUS'),\n"
        "}), encoding='utf-8')\n",
    )
    config = make_config(tmp_path)
    config.hook_commands = [
        _q(sys.executable) + " " + _q(str(script)) + " " + _q(str(marker)),
        "definitely-missing-hook-command",
    ]
    config.hook_timeout = 5.0

    def fake_download(url: str, **kwargs: Any) -> Any:
        yield ProgressEvent(kind="done", filename="/tmp/hook.mp4")

    service = EngineService(
        config,
        queue_store=QueueStore(tmp_path / "queue.json"),
        lock_path=False,
        probe_func=lambda url, **kw: make_media_info(),
        download_func=fake_download,
    )
    service.start()
    try:
        item = service.enqueue("https://example.com/watch?v=hook", title="Hook Title")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not marker.exists():
            time.sleep(0.02)
        assert marker.exists()
        payload = json.loads(marker.read_text(encoding="utf-8"))
        assert payload == {"event": "done", "title": "Hook Title", "status": "done"}
        assert service.queue_get(item["id"])["status"] == "done"
    finally:
        service.shutdown()
