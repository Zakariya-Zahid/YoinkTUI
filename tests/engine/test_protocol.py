"""Protocol envelope validation, limits, and error redaction tests."""

from __future__ import annotations

import json
import math
from typing import Any

import pytest
from yoink_engine.config import ConfigError
from yoink_engine.errors import DownloadError, EngineError, ErrorReason
from yoink_engine.protocol import (
    KNOWN_METHODS,
    MAX_LINE_BYTES,
    PROTOCOL_VERSION,
    encode_message,
    error_response,
    error_to_dict,
    event_envelope,
    extract_request_id,
    ok_response,
    parse_line,
    validate_params,
    validate_request,
)


def test_known_methods_cover_protocol_surface() -> None:
    expected = {
        "hello",
        "probe",
        "snapshot",
        "daemon.status",
        "daemon.shutdown",
        "queue.enqueue",
        "queue.list",
        "queue.get",
        "item.pause",
        "item.resume",
        "item.cancel",
        "item.retry",
        "item.remove",
        "history.list",
        "history.get",
        "history.stats",
    }
    assert expected <= KNOWN_METHODS


def test_parse_line_accepts_bytes_and_text() -> None:
    payload = b'{"v":1,"id":"a","method":"hello","params":{}}'
    assert parse_line(payload)["method"] == "hello"
    assert parse_line(payload.decode())["id"] == "a"
    assert parse_line('{"x": 1}\r\n') == {"x": 1}


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (b"\xff\xfe", "invalid_json"),
        (b"{not json", "invalid_json"),
        (b"[1,2,3]", "invalid_request"),
        (b"123", "invalid_request"),
        (b'"text"', "invalid_request"),
    ],
)
def test_parse_line_rejects_bad_input(raw: bytes, code: str) -> None:
    with pytest.raises(EngineError) as excinfo:
        parse_line(raw)
    assert excinfo.value.code == code


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_parse_line_rejects_non_finite_constants(token: str) -> None:
    with pytest.raises(EngineError) as excinfo:
        parse_line(f'{{"value": {token}}}')
    assert excinfo.value.code == "invalid_json"


def test_parse_line_enforces_max_size() -> None:
    oversized = b'{"x":"' + b"a" * MAX_LINE_BYTES + b'"}'
    with pytest.raises(EngineError) as excinfo:
        parse_line(oversized)
    assert excinfo.value.code == "message_too_large"

    with pytest.raises(EngineError) as excinfo:
        parse_line("a" * (MAX_LINE_BYTES + 1))
    assert excinfo.value.code == "message_too_large"


def test_extract_request_id() -> None:
    assert extract_request_id({"id": "abc"}) == "abc"
    assert extract_request_id({"id": ""}) is None
    assert extract_request_id({"id": 1}) is None
    assert extract_request_id({"id": "x" * 129}) is None
    assert extract_request_id([]) is None


def _request(method: str = "hello", params: Any = None, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "v": PROTOCOL_VERSION,
        "id": "req-1",
        "method": method,
        "params": {} if params is None else params,
    }
    payload.update(extra)
    return payload


def test_validate_request_basic() -> None:
    validated = validate_request(_request("queue.list"))
    assert validated == {"id": "req-1", "method": "queue.list", "params": {}}
    # params defaults to an empty object
    raw = _request("snapshot")
    del raw["params"]
    assert validate_request(raw)["params"] == {}


def test_validate_request_version_errors() -> None:
    raw = _request()
    del raw["v"]
    with pytest.raises(EngineError) as excinfo:
        validate_request(raw)
    assert excinfo.value.code == "invalid_request"
    assert excinfo.value.reason == "unsupported_version"

    for bad_version in (0, 2, -1, "1", True, 1.0):
        with pytest.raises(EngineError) as excinfo:
            validate_request(_request(v=bad_version))
        assert excinfo.value.code == "unsupported_version"


@pytest.mark.parametrize("bad_id", [None, "", 123, "x" * 129])
def test_validate_request_id_errors(bad_id: Any) -> None:
    raw = _request()
    raw["id"] = bad_id
    with pytest.raises(EngineError) as excinfo:
        validate_request(raw)
    assert excinfo.value.code == "invalid_request"


@pytest.mark.parametrize("bad_method", [None, "", 123, "x" * 65])
def test_validate_request_method_errors(bad_method: Any) -> None:
    raw = _request()
    raw["method"] = bad_method
    with pytest.raises(EngineError) as excinfo:
        validate_request(raw)
    assert excinfo.value.code == "invalid_request"


def test_validate_request_params_type_and_unknown_method() -> None:
    with pytest.raises(EngineError) as excinfo:
        validate_request(_request("queue.list", params=[]))
    assert excinfo.value.code == "invalid_params"

    with pytest.raises(EngineError) as excinfo:
        validate_request(_request("does.not.exist"))
    assert excinfo.value.code == "method_not_found"


def test_validate_request_non_dict() -> None:
    with pytest.raises(EngineError) as excinfo:
        validate_request([])
    assert excinfo.value.code == "invalid_request"


def test_hello_params() -> None:
    assert validate_params("hello", {}) == {"client_id": "", "subscribe": True}
    assert validate_params("hello", {"client_id": "desktop", "subscribe": False}) == {
        "client_id": "desktop",
        "subscribe": False,
    }
    for params in (
        {"client_id": 1},
        {"client_id": "x" * 129},
        {"subscribe": "yes"},
        {"unknown": True},
    ):
        with pytest.raises(EngineError) as excinfo:
            validate_params("hello", params)
        assert excinfo.value.code == "invalid_params"


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("https://example.com/v", True),
        ("http://example.com:8080/v?a=1#frag", True),
        ("  https://example.com/v  ", True),
        ("ftp://example.com/v", False),
        ("file:///etc/passwd", False),
        ("javascript:alert(1)", False),
        ("https://", False),
        ("https://example.com/v with space", False),
        ("https://example.com/v\nnext", False),
        ("", False),
        ("https://example.com/" + "a" * 5000, False),
    ],
)
def test_probe_url_validation(url: str, ok: bool) -> None:
    if ok:
        cleaned = validate_params("probe", {"url": url})
        assert cleaned["url"] == url.strip()
        assert cleaned["playlist"] is False
    else:
        with pytest.raises(EngineError) as excinfo:
            validate_params("probe", {"url": url})
        assert excinfo.value.code == "invalid_params"


def test_probe_params_missing_and_options() -> None:
    with pytest.raises(EngineError) as excinfo:
        validate_params("probe", {})
    assert excinfo.value.code == "invalid_params"

    cleaned = validate_params(
        "probe",
        {"url": "https://example.com/v", "playlist": True, "playlist_items": " 1-3 "},
    )
    assert cleaned == {
        "url": "https://example.com/v",
        "playlist": True,
        "playlist_items": "1-3",
    }
    with pytest.raises(EngineError):
        validate_params("probe", {"url": "https://example.com/v", "playlist": 1})
    for bad_items in ("", "   ", 3, "x" * 201):
        with pytest.raises(EngineError):
            validate_params("probe", {"url": "https://example.com/v", "playlist_items": bad_items})


def test_enqueue_params() -> None:
    url = "https://example.com/v"
    cleaned = validate_params(
        "queue.enqueue",
        {
            "url": url,
            "mode": "audio",
            "preset": "music",
            "title": "A title",
            "section": {"start": 1, "end": 2.5, "precise": True},
        },
    )
    assert cleaned == {
        "url": url,
        "mode": "audio",
        "preset": "music",
        "title": "A title",
        "section": {"start": 1.0, "end": 2.5, "precise": True},
    }
    assert validate_params("queue.enqueue", {"url": url}) == {"url": url}
    assert validate_params("queue.enqueue", {"url": url, "section": {"start": 0}}) == {
        "url": url,
        "section": {"start": 0.0, "end": None, "precise": False},
    }


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"url": 123},
        {"url": "https://example.com/v", "mode": "invalid"},
        {"url": "https://example.com/v", "mode": 1},
        {"url": "https://example.com/v", "preset": ""},
        {"url": "https://example.com/v", "preset": "x" * 65},
        {"url": "https://example.com/v", "preset": 7},
        {"url": "https://example.com/v", "title": 7},
        {"url": "https://example.com/v", "title": "x" * 501},
    ],
)
def test_enqueue_params_reject_invalid(params: dict[str, Any]) -> None:
    with pytest.raises(EngineError) as excinfo:
        validate_params("queue.enqueue", params)
    assert excinfo.value.code == "invalid_params"


@pytest.mark.parametrize(
    "section",
    [
        [],
        "0-1",
        {"start": -1},
        {"start": True},
        {"start": "0"},
        {"start": math.nan},
        {"start": math.inf},
        {"start": 0, "end": 0},
        {"start": 2, "end": 1},
        {"start": 0, "end": math.nan},
        {"start": 0, "end": "5"},
        {"start": 0, "end": 5, "precise": "yes"},
        {"start": 0, "extra": 1},
    ],
)
def test_section_validation_errors(section: Any) -> None:
    with pytest.raises(EngineError) as excinfo:
        validate_params("queue.enqueue", {"url": "https://example.com/v", "section": section})
    assert excinfo.value.code == "invalid_params"


@pytest.mark.parametrize(
    "method", ["queue.get", *sorted(m for m in KNOWN_METHODS if m.startswith("item."))]
)
def test_item_id_validation(method: str) -> None:
    assert validate_params(method, {"id": "abc"}) == {"id": "abc"}
    for bad in ({}, {"id": ""}, {"id": 1}, {"id": "x" * 129}, {"id": "abc", "extra": 1}):
        with pytest.raises(EngineError) as excinfo:
            validate_params(method, bad)
        assert excinfo.value.code == "invalid_params"


def test_history_params_validation() -> None:
    assert validate_params("history.list", {}) == {"query": "", "limit": 100, "offset": 0}
    assert validate_params(
        "history.list",
        {"query": "abc", "limit": 5, "offset": 2, "status": "done"},
    ) == {"query": "abc", "limit": 5, "offset": 2, "status": "done"}
    for bad in (
        {"query": 1},
        {"query": "x" * 201},
        {"limit": 0},
        {"limit": 1001},
        {"limit": True},
        {"limit": "5"},
        {"offset": -1},
        {"offset": True},
        {"status": "unknown"},
    ):
        with pytest.raises(EngineError) as excinfo:
            validate_params("history.list", bad)
        assert excinfo.value.code == "invalid_params"

    assert validate_params("history.get", {"id": 1}) == {"id": 1}
    for bad_id in (0, -1, "1", True, None):
        with pytest.raises(EngineError) as excinfo:
            validate_params("history.get", {"id": bad_id})
        assert excinfo.value.code == "invalid_params"


@pytest.mark.parametrize(
    "method", ["snapshot", "daemon.status", "daemon.shutdown", "queue.list", "history.stats"]
)
def test_no_param_methods_reject_params(method: str) -> None:
    assert validate_params(method, {}) == {}
    with pytest.raises(EngineError) as excinfo:
        validate_params(method, {"anything": 1})
    assert excinfo.value.code == "invalid_params"


@pytest.mark.parametrize(
    "key",
    [
        "extra_args",
        "ytdlp_args",
        "yt-dlp-arg",
        "YtDlp_Extra",
        "output_dir",
        "DOWNLOAD_DIR",
        "cookies",
        "cookies_file",
        "cookies_from_browser",
        "proxy",
        "shell",
        "command",
        "executable",
        "out_template",
    ],
)
def test_forbidden_param_keys_are_case_insensitive(key: str) -> None:
    with pytest.raises(EngineError) as excinfo:
        validate_params("queue.enqueue", {"url": "https://example.com/v", key: "x"})
    assert excinfo.value.code == "forbidden"
    assert "not allowed" in excinfo.value.message


def test_error_to_dict_and_redaction() -> None:
    err = EngineError(
        "failed with --proxy http://user:pass@proxy:8080 and token=abc",
        code="bad",
        reason="bad",
        hint="Authorization: Bearer secret-token",
        action="see https://example.com/x?token=abc",
    )
    detail = error_to_dict(err)
    assert detail["code"] == "bad"
    assert "pass@" not in detail["message"]
    assert "abc" not in detail["message"]
    assert "secret-token" not in detail["hint"]
    assert "token=abc" not in detail["action"]

    download = error_to_dict(DownloadError("403 forbidden", ErrorReason.AUTH))
    assert download["code"] == "auth"
    assert download["reason"] == "auth"
    assert "cookies" in download["hint"].lower()

    config_detail = error_to_dict(ConfigError("bad --cookies secret.txt"))
    assert config_detail["code"] == "invalid_config"
    assert "secret.txt" not in config_detail["message"]

    generic = error_to_dict(ValueError("proxy=http://u:p@host"))
    assert generic["code"] == "internal"
    assert "u:p@" not in generic["message"]


def test_response_and_event_envelopes() -> None:
    ok = ok_response("r1", {"x": 1})
    assert ok == {"v": 1, "id": "r1", "ok": True, "result": {"x": 1}}

    error = error_response(
        "r1",
        EngineError("boom token=supersecret", code="x", reason="x"),
    )
    assert error["ok"] is False
    assert error["id"] == "r1"
    assert "supersecret" not in error["error"]["message"]

    raw_error = error_response(None, {"code": "c", "message": "Bearer abcdef"})
    assert raw_error["id"] is None
    assert "abcdef" not in raw_error["error"]["message"]

    event = event_envelope("progress", {"id": "i1"}, seq=5)
    assert event == {"v": 1, "event": "progress", "seq": 5, "data": {"id": "i1"}}

    encoded = encode_message(ok)
    assert encoded.endswith(b"\n")
    assert json.loads(encoded) == ok
