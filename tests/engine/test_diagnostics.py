"""Diagnostics, redaction, logging, and support bundle tests."""

from __future__ import annotations

import io
import json
import logging
import os
import re
import stat
import tarfile
from pathlib import Path
from typing import Any

import pytest
from engine_test_helpers import make_config
from yoink_engine.config import AppConfig, load_config
from yoink_engine.diagnostics import (
    collect_doctor,
    create_support_bundle,
    default_bundle_path,
    render_doctor,
)
from yoink_engine.ipc import default_socket_path
from yoink_engine.library import LibraryStore
from yoink_engine.log import (
    REDACTED,
    RedactingFormatter,
    last_error_path,
    log_file_path,
    read_last_error,
    record_last_error,
    redact_data,
    redact_mapping,
    redact_text,
    redact_url,
    setup_logging,
)
from yoink_engine.queue import QueueItem, QueueStore
from yoink_engine.ytdlp import DependencyReport, DependencyStatus

# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------


def test_redact_url_and_sentence_urls() -> None:
    assert redact_url("") == ""
    assert redact_url("https://example.com/path") == "https://example.com/path"
    assert (
        redact_url("https://example.com/watch?v=1&token=abc#frag")
        == "https://example.com/watch?[redacted]"
    )
    assert (
        redact_url("https://user:pass@example.com/path?x=1")
        == "https://[redacted]@example.com/path?[redacted]"
    )
    assert redact_url("not a url password=secret") == "not a url password=[redacted]"
    assert (
        redact_text("See https://user:pass@example.com/v?token=abc, then.")
        == "See https://[redacted]@example.com/v?[redacted], then."
    )


def test_redact_text_contract_patterns() -> None:
    cases = {
        "Authorization: Bearer abcdef123456": ["abcdef123456"],
        "Proxy-Authorization: Basic dXNlcjpwYXNz": ["dXNlcjpwYXNz"],
        "Cookie: session=verysecret; token=abc": ["verysecret", "token=abc"],
        "Set-Cookie: sid=othersecret": ["othersecret"],
        "X-API-Key: keysecret": ["keysecret"],
        "X-Auth-Token: toksecret": ["toksecret"],
        "password=supersecret; user=bob": ["supersecret"],
        "secret: hiddenvalue": ["hiddenvalue"],
        '{"api_key": "jsonsecret", "ok": "value"}': ["jsonsecret"],
        "access_token=accesstoken refresh_token=refreshtoken": [
            "accesstoken",
            "refreshtoken",
        ],
        "proxy=http://user:proxypass@host:8080": ["user:proxypass"],
        "--cookies /secret/cookies.txt": ["/secret/cookies.txt"],
        "--cookies=/secret/cookies2.txt": ["/secret/cookies2.txt"],
        "--cookies-from-browser firefox:profile": ["firefox:profile"],
        "--proxy=http://u:p@host:80": ["http://u:p@host:80"],
        "--password hunter2 --pass=pass2 --token tok3": ["hunter2", "pass2", "tok3"],
        "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----": ["\nabc\n"],
        "Bearer longtoken12345": ["longtoken12345"],
        "Basic dXNlcjpwYXNz": ["dXNlcjpwYXNz"],
        "https://user:pass@host/path?x=secret#frag": ["user:pass", "secret", "frag"],
        "plain text 123": [],
    }
    for raw, secrets in cases.items():
        redacted = redact_text(raw)
        for secret in secrets:
            assert secret not in redacted, f"{secret!r} leaked in {redacted!r} from {raw!r}"
        if secrets:
            assert "[redacted]" in redacted, f"{raw!r} was not redacted: {redacted!r}"
    assert redact_text("plain text 123") == "plain text 123"
    assert redact_text("") == ""
    assert redact_text('{"api_key": "jsonsecret"}') == '{"api_key": [redacted]}'
    assert redact_text("password=supersecret; user=bob") == "password=[redacted]; user=bob"


def test_redact_data_mapping_and_formatter() -> None:
    payload = {
        "url": "https://example.com/v?token=secret",
        "nested": [{"password": "pw123"}, "Bearer abcdef12345", 42, None],
    }
    cleaned = redact_data(payload)
    assert cleaned["url"] == "https://example.com/v?[redacted]"
    assert cleaned["nested"][0] == {"password": "[redacted]"}
    assert cleaned["nested"][1] == REDACTED
    assert cleaned["nested"][2:] == [42, None]

    mapping = redact_mapping(
        {
            "YOINK_API_KEY": "supersecret",
            "YOINK_TOKEN": "tokensecret",
            "YOINK_WEBHOOK_URL": "https://hooks/x?token=abc",
            "YOINK_LOG_LEVEL": "debug token=abc",
            "HOME": "/home/user",
            "TERM": "xterm",
        }
    )
    assert mapping["YOINK_API_KEY"] == REDACTED
    assert mapping["YOINK_TOKEN"] == REDACTED
    assert mapping["YOINK_WEBHOOK_URL"] == REDACTED
    assert mapping["YOINK_LOG_LEVEL"] == "debug token=[redacted]"
    assert mapping["HOME"] == "/home/user"
    assert mapping["TERM"] == "xterm"

    formatter = RedactingFormatter("%(levelname)s %(message)s")
    record = logging.LogRecord(
        "yoink.test", logging.INFO, __file__, 1, "token=secretvalue", (), None
    )
    assert formatter.format(record) == "INFO token=[redacted]"


# ---------------------------------------------------------------------------
# Logging setup, rotation, opt-outs, env precedence
# ---------------------------------------------------------------------------


def test_setup_logging_rotates_redacts_and_bounds_backups(tmp_path: Path) -> None:
    config = AppConfig(
        download_dir=tmp_path / "downloads",
        log_level="DEBUG",
        log_max_bytes=1024,
        log_backup_count=2,
    )
    root = tmp_path / "log-root"
    try:
        logger = setup_logging(config, log_root=root, enabled=True)
        assert logger.name == "yoink"
        assert logger.propagate is False
        for index in range(80):
            logger.info(
                "event %d password=supersecret Authorization: Bearer tok%d %s",
                index,
                index,
                "x" * 40,
            )
        for handler in logging.getLogger("yoink").handlers:
            handler.flush()
        log_dir = root / "logs"
        names = sorted(path.name for path in log_dir.iterdir())
        assert "yoink.log" in names
        assert "yoink.log.1" in names
        assert "yoink.log.2" in names
        assert "yoink.log.3" not in names
        for path in log_dir.iterdir():
            text = path.read_text(encoding="utf-8")
            assert "supersecret" not in text
            assert "[redacted]" in text
        # Re-calling setup replaces tagged handlers instead of duplicating them.
        setup_logging(config, log_root=root, enabled=True)
        tagged = [
            handler
            for handler in logging.getLogger("yoink").handlers
            if getattr(handler, "_yoink_handler", False)
        ]
        assert len(tagged) == 1
    finally:
        setup_logging(enabled=False, log_root=root)
    assert not any(
        getattr(handler, "_yoink_handler", False) and handler.__class__.__name__ != "NullHandler"
        for handler in logging.getLogger("yoink").handlers
    )


def test_setup_logging_disabled_verbose_console_and_debug_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "log-root"
    config = AppConfig(download_dir=tmp_path / "downloads", log_enabled=False)
    try:
        logger = setup_logging(config, log_root=root)
        logger.warning("should not create a file")
        assert not (root / "logs").exists()

        stream = io.StringIO()
        logger = setup_logging(
            config,
            log_root=root,
            verbose=True,
            console=True,
            enabled=False,
            stream=stream,
        )
        logger.debug("debug token=supersecret")
        output = stream.getvalue()
        assert "debug token=[redacted]" in output
        assert "supersecret" not in output
        assert "DEBUG" in output
        assert not (root / "logs").exists()

        monkeypatch.setenv("DEBUG", "yoink")
        config2 = AppConfig(download_dir=tmp_path / "downloads", log_level="ERROR")
        stream2 = io.StringIO()
        logger = setup_logging(
            config2,
            log_root=root,
            console=True,
            enabled=False,
            stream=stream2,
        )
        logger.debug("env debug line")
        assert "DEBUG" in stream2.getvalue()
        assert "env debug line" in stream2.getvalue()

        monkeypatch.delenv("DEBUG", raising=False)
        config3 = AppConfig(download_dir=tmp_path / "downloads", log_level="ERROR")
        stream3 = io.StringIO()
        logger = setup_logging(
            config3,
            log_root=root,
            level="INFO",
            console=True,
            enabled=False,
            stream=stream3,
        )
        logger.info("info line")
        logger.debug("hidden debug")
        assert "INFO" in stream3.getvalue()
        assert "hidden debug" not in stream3.getvalue()
    finally:
        setup_logging(enabled=False, log_root=root)


def test_setup_logging_degrades_when_log_dir_unwritable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x", encoding="utf-8")
    config = AppConfig(download_dir=tmp_path / "downloads")
    try:
        logger = setup_logging(config, log_root=blocker)
        logger.warning("still works")
        assert any(handler.__class__.__name__ == "NullHandler" for handler in logger.handlers), [
            (type(handler).__name__, getattr(handler, "_yoink_handler", None))
            for handler in logger.handlers
        ]
    finally:
        setup_logging(enabled=False, log_root=tmp_path / "unused")


def test_logging_and_env_aliases_precedence(tmp_path: Path) -> None:
    env = {
        "YOINKTUI_LOG_LEVEL": "WARNING",
        "YOINK_LOG_LEVEL": "debug",
        "YOINKTUI_LOG_ENABLED": "true",
        "YOINK_LOG_ENABLED": "false",
        "YOINKTUI_QUALITY_CAP": "480",
        "YOINK_QUALITY_CAP": "720",
        "YOINK_DEFAULT_MODE": "audio",
        "YOINK_DAEMON_SOCKET": "~/custom.sock",
        "YOINK_HOOK_TIMEOUT": "12.5",
        "YOINK_HOOK_RETRIES": "2",
        "YOINK_HOOK_WEBHOOK_URL": "https://hooks.example/notify",
    }
    config = load_config(tmp_path / "missing.toml", env=env)
    assert config.log_level == "DEBUG"
    assert config.log_enabled is False
    assert config.quality_cap == 720
    assert config.default_mode == "audio"
    assert config.socket_path == "~/custom.sock"
    assert config.hook_timeout == 12.5
    assert config.hook_retries == 2
    assert config.hook_webhook_url == "https://hooks.example/notify"
    assert config.warnings == []

    legacy_only = load_config(
        tmp_path / "missing.toml",
        env={"YOINKTUI_LOG_LEVEL": "WARNING", "YOINKTUI_LOG_ENABLED": "0"},
    )
    assert legacy_only.log_level == "WARNING"
    assert legacy_only.log_enabled is False

    invalid = load_config(
        tmp_path / "missing.toml",
        env={
            "YOINK_LOG_LEVEL": "LOUD",
            "YOINK_LOG_ENABLED": "maybe",
            "YOINK_HOOK_TIMEOUT": "0",
            "YOINK_HOOK_RETRIES": "99",
            "YOINK_HOOK_WEBHOOK_URL": "ftp://bad",
            "YOINK_MAX_CONCURRENT_DOWNLOADS": "200",
        },
    )
    assert invalid.log_level == "INFO"
    assert invalid.log_enabled is True
    assert invalid.hook_timeout == 10.0
    assert invalid.hook_retries == 0
    assert invalid.hook_webhook_url == ""
    assert invalid.max_concurrent_downloads == 16
    assert len(invalid.warnings) >= 5


def test_config_file_logging_hooks_daemon_sections(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[download]
max_concurrent_downloads = 3

[logging]
level = "warning"
enabled = false
max_bytes = 2048
backup_count = 5

[hooks]
commands = ["notify {event}"]
webhook_url = "https://hooks.example/x"
timeout = 2.5
retries = 1

[daemon]
socket = "/tmp/yoink-test.sock"
""",
        encoding="utf-8",
    )
    config = load_config(path, env={})
    assert config.max_concurrent_downloads == 3
    assert config.log_level == "WARNING"
    assert config.log_enabled is False
    assert config.log_max_bytes == 2048
    assert config.log_backup_count == 5
    assert config.hook_commands == ["notify {event}"]
    assert config.hook_webhook_url == "https://hooks.example/x"
    assert config.hook_timeout == 2.5
    assert config.hook_retries == 1
    assert config.socket_path == "/tmp/yoink-test.sock"
    assert config.warnings == []

    # Unknown/invalid engine options degrade with warnings.
    path.write_text(
        """
[logging]
level = "loud"
max_bytes = 12
backup_count = 100
[daemon]
socket = 123
""",
        encoding="utf-8",
    )
    bad = load_config(path, env={})
    assert bad.log_level == "INFO"
    assert bad.log_max_bytes == 1_000_000
    assert bad.log_backup_count == 3
    assert bad.socket_path == ""
    assert bad.warnings


def test_record_last_error_is_redacted_on_disk(tmp_path: Path) -> None:
    assert read_last_error() == ""
    record_last_error(
        "download failed token=supersecret https://example.com/v?token=urlsecret",
        context="probe password=ctxsecret",
    )
    raw_file = last_error_path().read_text(encoding="utf-8")
    assert "supersecret" not in raw_file
    assert "urlsecret" not in raw_file
    assert "ctxsecret" not in raw_file
    assert "[redacted]" in raw_file
    read = read_last_error()
    assert "context: probe password=[redacted]" in read
    assert "token=[redacted]" in read


# ---------------------------------------------------------------------------
# Doctor
# ---------------------------------------------------------------------------


def _dep_report(ok: bool = True) -> DependencyReport:
    return DependencyReport(
        (
            DependencyStatus(
                tool="yt-dlp",
                path="/usr/bin/yt-dlp",
                version="2026.01.01",
                ok=ok,
                detail="token=toolsecret",
            ),
            DependencyStatus(
                tool="ffmpeg",
                path="/usr/bin/ffmpeg" if ok else None,
                version="6.1" if ok else None,
                ok=ok,
            ),
        )
    )


def test_collect_doctor_fields_and_redaction(tmp_path: Path) -> None:
    record_last_error("probe failed token=lastsecret", context="probe")
    config = make_config(
        tmp_path,
        proxy="http://user:proxysecret@proxy.example:8080",
        cookies_from_browser="firefox",
        warnings=["minor warning token=warnsecret"],
        download_dir=tmp_path / "downloads",
    )
    socket = tmp_path / "missing.sock"
    endpoint = default_socket_path(config, socket)
    report = collect_doctor(
        tmp_path / "config.toml",
        socket_path=socket,
        config=config,
        dependency_report=_dep_report(ok=False),
    )
    assert report["title"] == "Yoink Engine"
    assert report["engine"]["protocol_version"] == 1
    assert report["engine"]["protocol_minor"] == 0
    assert report["engine"]["version"]
    assert report["platform"]["system"]
    assert report["platform"]["python"]
    assert report["platform"]["executable"]
    assert report["dependencies_ok"] is False
    deps = {entry["tool"]: entry for entry in report["dependencies"]}
    assert deps["yt-dlp"]["ok"] is False
    assert deps["yt-dlp"]["detail"] == "token=[redacted]"
    assert "toolsecret" not in json.dumps(report)
    assert report["paths"]["config_file"] == str(tmp_path / "config.toml")
    assert report["paths"]["config_exists"] is False
    assert report["paths"]["socket"] == endpoint
    assert report["paths"]["support_bundle"] == "yoink --support-bundle"
    assert report["paths"]["log_file"].endswith(os.path.join("logs", "yoink.log"))
    assert report["logging"] == {
        "enabled": True,
        "level": "INFO",
        "max_bytes": 1_000_000,
        "backup_count": 3,
        "log_file": str(log_file_path()),
    }
    assert report["download_dir"]["writable"] is True
    assert report["download_dir"]["path"] == str(tmp_path / "downloads")
    assert report["cookies"] == {"configured": True, "source": "browser"}
    assert report["warnings"] == ["minor warning token=[redacted]"]
    assert "proxysecret" not in json.dumps(report)
    assert report["daemon"]["socket"] == endpoint
    assert report["daemon"]["running"] is False
    if os.name != "nt":
        assert report["daemon"]["detail"] == "socket not found"
    assert set(report["terminal"]) >= {"term", "colorterm", "term_program", "tty"}
    assert "lastsecret" not in report["last_error"]
    assert "token=[redacted]" in report["last_error"]


def test_render_doctor_variants(tmp_path: Path) -> None:
    socket = tmp_path / "missing.sock"
    config = make_config(
        tmp_path,
        cookies_from_browser="firefox",
        warnings=["watch out token=warnsecret"],
        download_dir=tmp_path / "downloads",
    )
    endpoint = default_socket_path(config, socket)
    ok_report = collect_doctor(
        tmp_path / "config.toml",
        socket_path=socket,
        config=config,
        dependency_report=_dep_report(ok=True),
    )
    text = render_doctor(ok_report)
    assert text.splitlines()[0] == "Yoink Engine doctor"
    assert "engine:" in text and "protocol v1.0" in text
    assert "platform:" in text
    assert "✓ yt-dlp: 2026.01.01 (/usr/bin/yt-dlp)" in text
    assert "! token=[redacted]" in text
    assert "✓ ffmpeg: 6.1 (/usr/bin/ffmpeg)" in text
    assert "✓ download dir is writable" in text
    assert "✓ cookies from browser configured" in text
    assert f"daemon: not running at {endpoint}" in text
    assert "log file:" in text
    assert "support bundle: yoink --support-bundle" in text
    assert "terminal: TERM=" in text
    assert "last error: (none)" in text
    assert "! watch out token=[redacted]" in text
    assert "warnsecret" not in text

    running = dict(ok_report)
    running["daemon"] = {
        "socket": endpoint,
        "running": True,
        "status": {"daemon": {"pid": 4242}},
    }
    running_text = render_doctor(running)
    assert f"✓ daemon running (pid 4242) at {endpoint}" in running_text

    file_report = dict(ok_report)
    file_report["cookies"] = {"configured": True, "source": "file"}
    assert "✓ cookies file configured" in render_doctor(file_report)

    blocker = tmp_path / "path-is-a-file"
    blocker.write_text("x", encoding="utf-8")
    unwritable = collect_doctor(
        tmp_path / "config.toml",
        socket_path=socket,
        config=make_config(tmp_path, download_dir=blocker),
        dependency_report=_dep_report(ok=True),
    )
    assert unwritable["download_dir"]["writable"] is False
    assert unwritable["download_dir"]["error"]
    assert "✗ download dir is not writable" in render_doctor(unwritable)


def test_collect_doctor_reports_running_daemon(tmp_path: Path, daemon_factory: Any) -> None:
    _daemon, endpoint, svc = daemon_factory()
    report = collect_doctor(
        tmp_path / "config.toml",
        socket_path=endpoint,
        config=svc.config,
        dependency_report=_dep_report(ok=True),
    )
    assert report["dependencies_ok"] is True
    assert report["daemon"]["running"] is True
    status = report["daemon"]["status"]
    assert status["daemon"]["socket"] == endpoint
    assert status["queue_count"] == 0
    assert "✓ daemon running" in render_doctor(report)


# ---------------------------------------------------------------------------
# Support bundles
# ---------------------------------------------------------------------------


def test_support_bundle_contents_redaction_and_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "config-root" / "yoinktui"
    config_dir.mkdir(parents=True)
    config_path = config_dir / "config.toml"
    download_dir = tmp_path / "downloads"
    cookies = tmp_path / "private-cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\ncookiecontentsupersecret\n", encoding="utf-8")

    proxy_secret = "proxysecret123"
    webhook_secret = "webhooksecret123"
    headersecret = "headersecret123"
    url_token = "urltoken123"
    title_secret = "titlesecret123"
    last_secret = "lastsecret123"
    log_secret = "logsecret123"
    rotated_secret = "rotatedsecret123"
    env_secret = "envsecret123"
    cookie_marker = "cookiecontentsupersecret"

    config_path.write_text(
        "\n".join(
            [
                "[download]",
                f"dir = {json.dumps(str(download_dir))}",
                "",
                "[network]",
                f"proxy = {json.dumps(f'http://user:{proxy_secret}@proxy.example:8080')}",
                f"cookies_file = {json.dumps(str(cookies))}",
                "extra_args = "
                + json.dumps(
                    [
                        "--add-header",
                        f"Authorization: Bearer {headersecret}",
                        "--proxy",
                        f"http://u:{proxy_secret}@proxy2.example:8080",
                    ]
                ),
                "",
                "[hooks]",
                "commands = "
                + json.dumps(
                    [
                        f"notify --token {webhook_secret} --cookies {cookies}",
                    ]
                ),
                f"webhook_url = {json.dumps(f'https://hooks.example/notify?token={webhook_secret}')}",
                "",
                "[logging]",
                'level = "DEBUG"',
            ]
        ),
        encoding="utf-8",
    )
    config = load_config(config_path, env={})
    assert config.cookies_file == cookies
    assert config.proxy and proxy_secret in config.proxy

    queue_store = QueueStore()
    queue = queue_store.load()
    item = QueueItem(
        url=f"https://example.com/watch?v=1&token={url_token}",
        title=f"Title token={title_secret}",
        uploader="Uploader",
        status="failed",
        error=f"password={last_secret}",
        out_template=str(download_dir / "x.%(ext)s"),
    )
    queue.add(item)
    queue_store.save(queue)
    history = LibraryStore()
    record_id = history.record_start(item)
    history.record_finish(
        record_id,
        status="failed",
        path=f"/tmp/file token={title_secret}.mp4",
        error=f"network token={url_token}",
    )
    history.close()

    record_last_error(
        f"download failed password={last_secret}",
        context=f"item token={title_secret}",
    )

    logger = setup_logging(config, enabled=True)
    logger.warning(
        "secret log line token=%s --cookies %s url=https://example.com/v?token=%s",
        log_secret,
        cookies,
        url_token,
    )
    for handler in logging.getLogger("yoink").handlers:
        handler.flush()
    setup_logging(enabled=False)
    rotated = config_dir.parent.parent / "data" / "yoinktui" / "logs" / "yoink.log.1"
    # The isolated data directory is created under tmp_path/data by conftest.
    rotated_dir = log_file_path().parent
    rotated = rotated_dir / "yoink.log.1"
    rotated.write_text(
        f"rotated line token={rotated_secret} https://example.com/v?token={url_token}\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("YOINK_TOKEN", env_secret)
    monkeypatch.setenv("YOINK_LOG_LEVEL", "debug")
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("UNRELATED_SECRET", "unrelatedsecret999")

    target = create_support_bundle(
        tmp_path / "out" / "bundle.tar.gz",
        config_path=config_path,
        config=config,
    )
    assert target.is_file()
    if os.name != "nt":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600

    with tarfile.open(target, "r:gz") as archive:
        members = {}
        for member in archive.getmembers():
            assert member.isfile()
            assert member.mode == 0o600
            extracted = archive.extractfile(member)
            assert extracted is not None
            members[member.name] = extracted.read()

    expected = {
        "manifest.json",
        "doctor.txt",
        "doctor.json",
        "config.redacted.toml",
        "config.redacted.json",
        "queue.summary.json",
        "history.summary.json",
        "environment.json",
        "last_error.txt",
        "logs/yoink.log",
        "logs/yoink.log.1",
    }
    assert expected.issubset(members)

    manifest = json.loads(members["manifest.json"])
    assert manifest["engine_version"]
    assert manifest["protocol_version"] == 1
    assert manifest["redaction"] == "[redacted]"
    assert set(manifest["files"]) == set(members)
    assert manifest["created_at"]

    all_text = b"\n".join(members.values()).decode("utf-8", errors="replace")
    secrets = [
        proxy_secret,
        str(cookies),
        cookie_marker,
        webhook_secret,
        headersecret,
        url_token,
        title_secret,
        last_secret,
        log_secret,
        rotated_secret,
        env_secret,
        "unrelatedsecret999",
    ]
    for secret in secrets:
        assert secret not in all_text, f"{secret!r} leaked into support bundle"

    config_toml = members["config.redacted.toml"].decode("utf-8")
    assert 'proxy = "[redacted]"' in config_toml
    assert 'webhook_url = "[redacted]"' in config_toml
    assert 'cookies_file = ""' in config_toml
    assert "[redacted]" in config_toml

    config_json = json.loads(members["config.redacted.json"])
    assert config_json["network"]["proxy"] == "[redacted]"
    assert config_json["network"]["cookies_file"] == ""
    assert config_json["hooks"]["webhook_url"] == "[redacted]"
    assert config_json["hooks"]["commands"][0].count("[redacted]") >= 2

    queue_summary = json.loads(members["queue.summary.json"])
    assert queue_summary["total"] == 1
    assert queue_summary["counts"] == {"failed": 1}
    queued = queue_summary["items"][0]
    assert queued["url"] == "https://example.com/watch?[redacted]"
    assert "token=[redacted]" in queued["title"]
    assert "password=[redacted]" in queued["error"]

    history_summary = json.loads(members["history.summary.json"])
    assert history_summary["available"] is True
    assert history_summary["stats"]["total"] == 1
    assert history_summary["stats"]["failed"] == 1
    record = history_summary["records"][0]
    assert record["url"] == "https://example.com/watch?[redacted]"
    assert "token=[redacted]" in record["title"]
    assert "token=[redacted]" in record["path"]
    assert "token=[redacted]" in record["error_reason"]

    environment = json.loads(members["environment.json"])
    assert environment["YOINK_TOKEN"] == "[redacted]"
    assert environment["YOINK_LOG_LEVEL"] == "debug"
    assert environment["TERM"] == "xterm-256color"
    assert environment["HOME"] == str(tmp_path / "home")
    assert "UNRELATED_SECRET" not in environment

    last_error = members["last_error.txt"].decode("utf-8")
    assert "password=[redacted]" in last_error
    assert "token=[redacted]" in last_error

    doctor_json = json.loads(members["doctor.json"])
    assert doctor_json["engine"]["protocol_version"] == 1
    assert "Yoink Engine doctor" in members["doctor.txt"].decode("utf-8")
    assert "[redacted]" in members["logs/yoink.log"].decode("utf-8")
    assert "[redacted]" in members["logs/yoink.log.1"].decode("utf-8")


def test_support_bundle_output_paths_and_failure_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = make_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    now = default_bundle_path()
    assert now.parent == tmp_path
    assert re.fullmatch(r"yoink-support-\d{8}-\d{6}\.tar\.gz", now.name)

    default_target = create_support_bundle(config=config)
    assert default_target.parent == tmp_path
    assert default_target.is_file()
    assert re.fullmatch(r"yoink-support-\d{8}-\d{6}\.tar\.gz", default_target.name)

    existing_dir = tmp_path / "bundles"
    existing_dir.mkdir()
    in_dir = create_support_bundle(existing_dir, config=config)
    assert in_dir.parent == existing_dir
    assert in_dir.is_file()
    assert re.fullmatch(r"yoink-support-\d{8}-\d{6}\.tar\.gz", in_dir.name)

    trailing_dir = tmp_path / "created-dir"
    trailing_target = create_support_bundle(str(trailing_dir) + os.sep, config=config)
    assert trailing_dir.is_dir()
    assert trailing_target.parent == trailing_dir
    assert trailing_target.is_file()

    failure_target = tmp_path / "failure.tar.gz"
    import yoink_engine.diagnostics as diagnostics

    def explode(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("tar failed")

    monkeypatch.setattr(diagnostics.tarfile, "open", explode)
    with pytest.raises(RuntimeError, match="tar failed"):
        create_support_bundle(failure_target, config=config)
    assert not failure_target.exists()
