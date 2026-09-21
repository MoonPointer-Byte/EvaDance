from __future__ import annotations

import subprocess

import pytest

from slicer.process_control import run_ffmpeg


def test_run_ffmpeg_isolates_terminal_signals(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    def fake_run(command, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("slicer.process_control.subprocess.run", fake_run)

    run_ffmpeg(["ffmpeg", "-version"])

    assert captured["start_new_session"] is True
    assert captured["check"] is False


def test_run_ffmpeg_reports_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "slicer.process_control.subprocess.run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 255, stdout="", stderr="received signal"),
    )

    with pytest.raises(RuntimeError, match="exit code 255.*received signal"):
        run_ffmpeg(["ffmpeg", "-i", "input.mp4"])
