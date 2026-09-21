from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from slicer.subtitle_gen import asr, ocr
from slicer.subtitle_gen.settings import SubtitleGenSettings


def test_faster_whisper_model_is_reused_across_videos(tmp_path: Path, monkeypatch) -> None:
    created: list[object] = []

    class FakeModel:
        def __init__(self, *args, **kwargs) -> None:
            created.append(self)

        def transcribe(self, *args, **kwargs):
            return iter([SimpleNamespace(text=" Hello ", start=0.0, end=1.0)]), object()

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=FakeModel))
    asr._load_faster_whisper_model.cache_clear()
    settings = SubtitleGenSettings(asr_model="test-model", asr_device="cpu", asr_compute_type="int8")

    first = asr._NativeFasterWhisperRunner(
        model_name=settings.asr_model,
        device=settings.asr_device,
        compute_type=settings.asr_compute_type,
        download_root=settings.faster_whisper_download_root,
    )
    second = asr._NativeFasterWhisperRunner(
        model_name=settings.asr_model,
        device=settings.asr_device,
        compute_type=settings.asr_compute_type,
        download_root=settings.faster_whisper_download_root,
    )
    first.transcribe(tmp_path / "one.wav", language="en", use_vad=True)
    second.transcribe(tmp_path / "two.wav", language="en", use_vad=True)

    assert len(created) == 1
    assert asr._load_faster_whisper_model.cache_info().hits == 1
    asr._load_faster_whisper_model.cache_clear()


def test_paddle_ocr_runner_is_reused_by_language(monkeypatch) -> None:
    created: list[str] = []

    class FakeRunner:
        def __init__(self, *, lang: str) -> None:
            created.append(lang)

    monkeypatch.setattr(ocr, "PaddleOCRRunner", FakeRunner)
    ocr._shared_ocr_runner.cache_clear()

    assert ocr._shared_ocr_runner("en") is ocr._shared_ocr_runner("en")
    assert created == ["en"]
    ocr._shared_ocr_runner.cache_clear()
