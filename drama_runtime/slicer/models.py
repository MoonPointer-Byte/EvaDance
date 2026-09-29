from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SubtitleLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    text: str

    @field_validator("end_ms")
    @classmethod
    def end_after_start(cls, value: int, info) -> int:
        start = info.data.get("start_ms")
        if start is not None and value < start:
            raise ValueError("end_ms must be >= start_ms")
        return value


class EpisodeSubtitle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    episode: int = Field(ge=1)
    lines: list[SubtitleLine]
    subtitle_missing: bool
    subtitle_source: Literal["original", "asr_ocr_merged", "asr", "ocr"]


class VideoMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    episode: int = Field(ge=1)
    path: str
    duration_ms: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    fps: float = Field(gt=0)
    aspect: Literal["9:16", "16:9", "3:4", "other"]


class HookCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    episode: int = Field(ge=1)
    time_ms: int = Field(ge=0)
    pattern: Literal["emotion", "supernatural", "identity", "visual", "suspense"]
    matched_keywords: list[str]
    hook_text: str
    followup_text: str
    followup_tension: Literal["strong", "weak", "unknown"]
    star: int = Field(ge=1, le=5)
    needs_visual_confirm: bool
    risk_flags: list[str]


class BreakpointCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    episode: int = Field(ge=1)
    time_ms: int = Field(ge=0)
    pattern: Literal["suspense_reveal", "sudden_action", "identity_expose", "relation_shift"]
    matched_keywords: list[str]
    breakpoint_text: str
    star: int = Field(ge=1, le=5)
    risk_flags: list[str]


class PosterFrameSegment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    episode: int = Field(ge=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    should_skip: bool
    static_duration_ms: int = Field(ge=0)
    avg_static_diff: float = Field(ge=0)
    jump_diff: float = Field(ge=0)
    confidence: float = Field(ge=0, le=1)
    ocr_text: str
    title_match: bool
    sample_path: str | None
    risk_flags: list[str]


class EpisodeStoryTag(BaseModel):
    model_config = ConfigDict(extra="forbid")

    episode: int = Field(ge=1)
    summary: str
    main_line: str
    key_characters: list[str]


class CoherenceCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    hook_episode: int = Field(ge=1)
    breakpoint_episode: int = Field(ge=1)
    episode_span: int = Field(ge=0)
    coherence_score: int = Field(ge=1, le=10)
    coherence_factor: float = Field(ge=0, le=1)
    method: Literal["single_episode", "heuristic", "llm", "heuristic_after_llm_error"]
    review_status: Literal["auto_pass", "needs_review"]
    review_reasons: list[str]
    shared_characters: list[str]
    shared_keywords: list[str]
    evidence: str


class ClipSegment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    episode: int = Field(ge=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)

    @field_validator("end_ms")
    @classmethod
    def segment_end_after_start(cls, value: int, info) -> int:
        start = info.data.get("start_ms")
        if start is not None and value < start:
            raise ValueError("end_ms must be >= start_ms")
        return value


class ClipRecipe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    hook_id: str
    breakpoint_id: str
    hook_star: int = Field(default=0, ge=0, le=5)
    breakpoint_star: int = Field(default=0, ge=0, le=5)
    method: Literal["straight", "prepend_highlight"]
    segments: list[ClipSegment]
    total_duration_ms: int = Field(ge=0)
    duration_tier: Literal["S", "M", "L", "XL"]
    priority_score: float = Field(ge=0)
    coherence_score: int = Field(ge=1, le=10)
    review_status: Literal["auto_pass", "needs_review", "rejected"]
    review_reasons: list[str]
