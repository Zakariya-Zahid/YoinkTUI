"""Tests for pause/resume/cancel process control (POSIX)."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from yoinktui.backend.ytdlp import DownloadControl


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX-only")
def test_pause_resume_cancel() -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        start_new_session=True,
    )
    control = DownloadControl()
    control.attach(proc)
    try:
        assert control.pause() is True
        assert control.paused is True
        assert proc.poll() is None

        assert control.resume() is True
        assert control.paused is False

        control.cancel()
        proc.wait(timeout=10)
        assert proc.returncode is not None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX-only")
def test_cancel_while_paused_resumes_and_terminates() -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        start_new_session=True,
    )
    control = DownloadControl()
    control.attach(proc)
    try:
        assert control.pause() is True
        assert control.paused is True
        control.cancel()
        proc.wait(timeout=10)
        assert proc.returncode is not None
        assert control.cancelled is True
        assert control.paused is False
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX-only")
def test_cancel_cleanup_reaches_child_process_group(tmp_path) -> None:
    ready = tmp_path / "child-ready"
    term = tmp_path / "child-term"
    child_code = (
        "import pathlib, signal, sys, time\n"
        "ready, term = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])\n"
        "def _handle(*_):\n"
        "    term.write_text('killed', encoding='utf-8')\n"
        "    raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM, _handle)\n"
        "ready.write_text('ready', encoding='utf-8')\n"
        "time.sleep(30)\n"
    )
    parent_code = (
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2], sys.argv[3]])\n"
        "time.sleep(30)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", parent_code, child_code, str(ready), str(term)],
        start_new_session=True,
    )
    control = DownloadControl()
    control.attach(proc)
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists(), "child helper did not start"
        control.cancel()
        proc.wait(timeout=10)
        deadline = time.monotonic() + 5
        while not term.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert term.exists(), "SIGTERM did not reach the child in the process group"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_detach_keeps_state_consistent() -> None:
    control = DownloadControl()
    control.detach()
    assert control.paused is False
    # Without an attached process these are safe no-ops.  ``resume`` reports
    # "now running", which is true even when nothing was paused.
    assert control.pause() is False
    assert control.resume() is True
