from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from slicer.tool_paths import with_media_tool_overrides
from pydantic import BaseModel, ConfigDict, Field


class SubtitleGenSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    strategy: str = "asr_primary_ocr_verify"
    asr_engine: Literal["auto", "faster-whisper", "whisper-cpp"] = "faster-whisper"
    asr_lang: str = "en"
    asr_model: str = "large-v3-turbo"
    asr_use_vad: bool = True
    asr_device: str = "auto"
    asr_compute_type: str = "auto"
    faster_whisper_download_root: str | None = None
    whisper_execution_timeout_sec: float = Field(default=600.0, gt=0)
    whisper_queue_timeout_sec: float | None = Field(default=1800.0, gt=0)
    whisper_cpp_bin: str | None = None
    whisper_cpp_model: str | None = None
    whisper_cpp_threads: int = Field(default=8, ge=1)
    whisper_cpp_vad_model: str | None = None

    ocr_engine: Literal["paddleocr"] = "paddleocr"
    ocr_lang: str = "en"
    subtitle_roi: str = "bottom_20"
    ocr_preprocess: bool = True
    ocr_max_lines: int | None = None
    ocr_every_n: int = Field(default=1, ge=1)
    ocr_min_confidence: float = Field(default=0.35, ge=0, le=1)
    ocr_execution_timeout_sec: float = Field(default=120.0, gt=0)
    ocr_queue_timeout_sec: float | None = Field(default=300.0, gt=0)
    ocr_refine_timing: bool = True
    ocr_refine_min_duration_ms: int = Field(default=12000, ge=1000)
    ocr_refine_scan_step_ms: int = Field(default=750, ge=250)
    ocr_refine_match_threshold: float = Field(default=0.55, ge=0, le=1)
    ocr_refine_pad_ms: int = Field(default=200, ge=0)
    srt_ocr_align_sample_count: int = Field(default=3, ge=1)
    srt_ocr_align_match_threshold: float = Field(default=0.45, ge=0, le=1)
    srt_ocr_align_min_pass_ratio: float = Field(default=0.5, ge=0, le=1)
    srt_ocr_align_min_readable: int = Field(default=2, ge=1)

    use_llm_merge: bool = True
    manual_overrides_file: str | None = None
    fallback_asr_only: bool = True
    fallback_ocr_only: bool = True
    regenerate_on_misalign: bool = False

    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    ffprobe_execution_timeout_sec: float = Field(default=60.0, gt=0)
    ffmpeg_execution_timeout_sec: float = Field(default=3600.0, gt=0)
    lightweight_ffmpeg_execution_timeout_sec: float = Field(default=900.0, gt=0)
    media_termination_grace_sec: float = Field(default=10.0, gt=0)


def load_settings(path: Path | None = None) -> SubtitleGenSettings:
    if path is None:
        path = Path("config/settings.yaml")
    if not path.exists():
        return SubtitleGenSettings(**with_media_tool_overrides({}))
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return SubtitleGenSettings(**with_media_tool_overrides(data.get("subtitle_gen") or {}))
