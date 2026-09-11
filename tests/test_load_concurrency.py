"""并发上限与 mock 路径的轻量单测（不打真实 AI）。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest


def test_video_review_max_concurrent_clamp(monkeypatch):
    from backend.plugins.tools_video_review import service as vr

    monkeypatch.setenv("VIDEO_REVIEW_MAX_CONCURRENT", "30")
    assert vr.max_concurrent_jobs() == 30
    monkeypatch.setenv("VIDEO_REVIEW_MAX_CONCURRENT", "999")
    assert vr.max_concurrent_jobs() == 64
    monkeypatch.setenv("VIDEO_REVIEW_MAX_CONCURRENT", "0")
    assert vr.max_concurrent_jobs() == 1


def test_video_review_stub_engine_path(monkeypatch):
    from backend.plugins.tools_video_review import service as vr

    monkeypatch.setenv("VIDEO_REVIEW_STUB_ENGINE", "1")
    p = vr._engine_script()
    assert p.name == "stub_video_review_engine.py"
    assert p.is_file()


def test_subtitle_max_concurrent_and_mock(monkeypatch, tmp_path):
    from backend.plugins.tools_subtitle_extract import service as se

    monkeypatch.setenv("SUBTITLE_EXTRACT_MAX_CONCURRENT", "8")
    assert se.max_concurrent_jobs() == 8
    monkeypatch.setenv("SUBTITLE_EXTRACT_MAX_CONCURRENT", "100")
    assert se.max_concurrent_jobs() == 64

    fake = tmp_path / "a.mp4"
    fake.write_bytes(b"not-a-real-video")
    payload = se._call_mock_whisper(fake, language="zh", filename="ep001.mp4")
    assert payload["segments"]
    srt = se.segments_to_srt(payload["segments"])
    assert "-->" in srt
    assert "[mock]" in srt


def test_subtitle_normalize_mock_provider():
    from backend.plugins.tools_subtitle_extract import service as se

    assert se._normalize_provider("mock") == "mock"
    assert se._normalize_provider("loadtest") == "mock"
