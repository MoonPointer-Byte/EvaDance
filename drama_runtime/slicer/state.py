from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from slicer.atomic_io import atomic_write_text


StageName = Literal["preprocess", "subtitle", "detect", "poster", "coherence", "variant", "render"]
StageStatus = Literal["pending", "running", "completed", "failed", "skipped", "paused"]


class StageState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: StageStatus = "pending"
    progress: int = Field(default=0, ge=0, le=100)
    message: str = ""
    started_at: str | None = None
    completed_at: str | None = None
    error: str | None = None
    artifacts: dict[str, str] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)


class PipelineState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    drama_id: str
    status: StageStatus = "pending"
    current_stage: StageName | None = None
    progress: int = Field(default=0, ge=0, le=100)
    message: str = ""
    created_at: str
    updated_at: str
    stages: dict[StageName, StageState] = Field(default_factory=dict)


_STAGE_PROGRESS: dict[StageName, tuple[int, int]] = {
    "preprocess": (0, 15),
    "subtitle": (15, 45),
    "detect": (45, 55),
    "poster": (55, 62),
    "coherence": (62, 72),
    "variant": (72, 82),
    "render": (82, 100),
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_state(path: Path, *, drama_id: str) -> PipelineState:
    if path.exists():
        return PipelineState(**json.loads(path.read_text(encoding="utf-8")))
    now = utc_now()
    return PipelineState(drama_id=drama_id, created_at=now, updated_at=now)


def save_state(path: Path, state: PipelineState) -> None:
    atomic_write_text(path, state.model_dump_json(indent=2) + "\n")


def mark_stage_running(path: Path, *, drama_id: str, stage: StageName, message: str) -> PipelineState:
    state = load_state(path, drama_id=drama_id)
    now = utc_now()
    start_progress, _end_progress = _STAGE_PROGRESS[stage]
    stage_state = state.stages.get(stage, StageState())
    stage_state.status = "running"
    stage_state.progress = 0
    stage_state.message = message
    stage_state.started_at = stage_state.started_at or now
    stage_state.completed_at = None
    stage_state.error = None
    state.stages[stage] = stage_state
    state.status = "running"
    state.current_stage = stage
    state.progress = start_progress
    state.message = message
    state.updated_at = now
    save_state(path, state)
    return state


def mark_stage_completed(
    path: Path,
    *,
    drama_id: str,
    stage: StageName,
    message: str,
    artifacts: dict[str, Path | str] | None = None,
    metrics: dict[str, Any] | None = None,
    overall_completed: bool = True,
) -> PipelineState:
    state = load_state(path, drama_id=drama_id)
    now = utc_now()
    _start_progress, end_progress = _STAGE_PROGRESS[stage]
    stage_state = state.stages.get(stage, StageState())
    stage_state.status = "completed"
    stage_state.progress = 100
    stage_state.message = message
    stage_state.completed_at = now
    stage_state.error = None
    if artifacts is not None:
        stage_state.artifacts = {key: str(value) for key, value in artifacts.items()}
    if metrics is not None:
        stage_state.metrics = metrics
    state.stages[stage] = stage_state
    state.status = "completed" if overall_completed else "running"
    state.current_stage = stage
    state.progress = end_progress
    state.message = message
    state.updated_at = now
    save_state(path, state)
    return state


def mark_stage_progress(
    path: Path,
    *,
    drama_id: str,
    stage: StageName,
    progress: int,
    message: str,
) -> PipelineState:
    state = load_state(path, drama_id=drama_id)
    now = utc_now()
    start_progress, end_progress = _STAGE_PROGRESS[stage]
    stage_progress = max(0, min(100, int(progress)))
    stage_state = state.stages.get(stage, StageState())
    stage_state.status = "running"
    stage_state.progress = stage_progress
    stage_state.message = message
    stage_state.started_at = stage_state.started_at or now
    stage_state.completed_at = None
    stage_state.error = None
    state.stages[stage] = stage_state
    state.status = "running"
    state.current_stage = stage
    state.progress = start_progress + round((end_progress - start_progress) * (stage_progress / 100))
    state.message = message
    state.updated_at = now
    save_state(path, state)
    return state


def mark_stage_paused(
    path: Path,
    *,
    drama_id: str,
    stage: StageName,
    message: str = "Paused by user",
) -> PipelineState:
    state = load_state(path, drama_id=drama_id)
    now = utc_now()
    stage_state = state.stages.get(stage, StageState())
    stage_state.status = "paused"
    stage_state.message = message
    stage_state.completed_at = now
    stage_state.error = None
    state.stages[stage] = stage_state
    state.status = "paused"
    state.current_stage = stage
    state.message = message
    state.updated_at = now
    save_state(path, state)
    return state


def mark_stage_failed(
    path: Path,
    *,
    drama_id: str,
    stage: StageName,
    error: str,
) -> PipelineState:
    state = load_state(path, drama_id=drama_id)
    now = utc_now()
    stage_state = state.stages.get(stage, StageState())
    stage_state.status = "failed"
    stage_state.message = "failed"
    stage_state.error = error
    stage_state.completed_at = now
    state.stages[stage] = stage_state
    state.status = "failed"
    state.current_stage = stage
    state.message = error
    state.updated_at = now
    save_state(path, state)
    return state
