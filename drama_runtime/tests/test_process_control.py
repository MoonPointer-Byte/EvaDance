from __future__ import annotations

import logging
import os
import signal
import sys
import time
from pathlib import Path

import pytest

from slicer.process_control import (
    MediaExecutionCancelled,
    MediaExecutionTimeout,
    PermanentMediaError,
    RetryableMediaError,
    media_execution_context,
    run_ffmpeg,
)


def _wait_until_dead(pid: int, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.02)
    pytest.fail(f"process {pid} is still alive")


@pytest.mark.skipif(os.name != "posix", reason="process-group signals require POSIX")
def test_hard_timeout_terminates_kills_and_reaps_process_group(tmp_path: Path) -> None:
    pid_path = tmp_path / "media.pid"
    command = [
        sys.executable,
        "-c",
        (
            "import os,signal,time,sys;"
            "open(sys.argv[1],'w').write(str(os.getpid()));"
            "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
            "time.sleep(30)"
        ),
        str(pid_path),
    ]

    with pytest.raises(MediaExecutionTimeout) as caught:
        run_ffmpeg(command, timeout_sec=0.15, termination_grace_sec=0.1, operation="timeout-test")

    pid = int(pid_path.read_text())
    assert caught.value.timeout_sec == pytest.approx(0.15)
    assert caught.value.termination_signal == signal.SIGKILL
    _wait_until_dead(pid)


@pytest.mark.skipif(os.name != "posix", reason="process-group signals require POSIX")
def test_cancel_stops_running_media_and_prevents_a_new_process(tmp_path: Path) -> None:
    pid_path = tmp_path / "media.pid"
    cancel_path = tmp_path / "cancel"
    command = [
        sys.executable,
        "-c",
        "import os,time,sys;open(sys.argv[1],'w').write(str(os.getpid()));time.sleep(30)",
        str(pid_path),
    ]
    token = media_execution_context.set(
        {
            "job_id": "job-cancel",
            "project_id": "project-cancel",
            "cancel_check": cancel_path.exists,
        }
    )
    try:
        import threading

        timer = threading.Timer(0.1, cancel_path.touch)
        timer.start()
        with pytest.raises(MediaExecutionCancelled):
            run_ffmpeg(command, timeout_sec=5, termination_grace_sec=0.2, operation="cancel-test")
        timer.join()
        _wait_until_dead(int(pid_path.read_text()))

        with pytest.raises(MediaExecutionCancelled, match="before process start"):
            run_ffmpeg(command, timeout_sec=5, operation="cancel-before-start")
    finally:
        media_execution_context.reset(token)


@pytest.mark.parametrize(
    ("diagnostic", "expected"),
    [
        ("Input/output error while reading network mount", RetryableMediaError),
        ("Invalid data found when processing input", PermanentMediaError),
    ],
)
def test_media_failures_are_classified(diagnostic: str, expected: type[Exception]) -> None:
    command = [sys.executable, "-c", "import sys;sys.stderr.write(sys.argv[1]);sys.exit(2)", diagnostic]
    with pytest.raises(expected):
        run_ffmpeg(command, timeout_sec=2, operation="classification-test")


def test_media_lifecycle_log_contains_context_and_redacts_secrets(caplog: pytest.LogCaptureFixture) -> None:
    token = media_execution_context.set({"job_id": "job-1", "project_id": "project-1"})
    try:
        with caplog.at_level(logging.INFO, logger="slicer.process_control"):
            run_ffmpeg(
                [sys.executable, "-c", "pass", "--token", "do-not-log"],
                timeout_sec=2,
                operation="probe",
                source_path=Path("input.mp4"),
                output_path=Path("output.json"),
            )
    finally:
        media_execution_context.reset(token)

    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "service=drama-media" in messages
    assert "job_id=job-1" in messages
    assert "project_id=project-1" in messages
    assert "operation=probe" in messages
    assert "pid=" in messages and "pgid=" in messages
    assert "started_at=" in messages and "finished_at=" in messages
    assert "duration_sec=" in messages and "exit_code=0" in messages
    assert "do-not-log" not in messages
    assert "<redacted>" in messages


def test_registry_entry_is_removed_after_normal_exit(tmp_path: Path) -> None:
    registry = tmp_path / "registry"
    token = media_execution_context.set(
        {"job_id": "job-registry", "project_id": "project-registry", "registry_dir": registry}
    )
    try:
        run_ffmpeg([sys.executable, "-c", "pass"], timeout_sec=2, operation="registry-test")
    finally:
        media_execution_context.reset(token)
    assert list(registry.glob("*.json")) == []
