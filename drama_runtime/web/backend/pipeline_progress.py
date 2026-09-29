"""Single-source stage-to-overall progress mapping for the full pipeline."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StageRange:
    start: int
    end: int

    def map(self, stage_progress: int) -> int:
        progress = int(stage_progress)
        if not 0 <= progress <= 100:
            raise ValueError("Stage progress must be between 0 and 100")
        return self.start + round((self.end - self.start) * progress / 100)


FULL_PIPELINE_STAGES = (
    "preprocess",
    "subtitle",
    "detect",
    "poster",
    "coherence",
    "variant",
    "render",
)

# Expensive per-episode media/subtitle stages receive the largest spans.  The
# remaining stages expose honest start/end progress until they gain natural
# item-level callbacks.
FULL_PIPELINE_STAGE_RANGES = {
    "preprocess": StageRange(0, 20),
    "subtitle": StageRange(20, 50),
    "detect": StageRange(50, 60),
    "poster": StageRange(60, 65),
    "coherence": StageRange(65, 72),
    "variant": StageRange(72, 82),
    "render": StageRange(82, 100),
}


def overall_progress_for(stage: str, stage_progress: int) -> int:
    try:
        stage_range = FULL_PIPELINE_STAGE_RANGES[stage]
    except KeyError as exc:
        raise ValueError(f"Unknown full pipeline stage: {stage}") from exc
    return stage_range.map(stage_progress)


class FullPipelineProgressReporter:
    """Map stage progress and commit it through JobStore ownership checks."""

    owner = "full_pipeline"

    def __init__(self, store, item: dict):
        self.store = store
        self.item = item

    def report(self, stage: str, stage_progress: int, message: str | None = None) -> int:
        overall_progress = overall_progress_for(stage, stage_progress)
        self.store.update_business_progress(
            self.item,
            owner=self.owner,
            stage=stage,
            stage_progress=stage_progress,
            overall_progress=overall_progress,
            message=message,
        )
        return overall_progress

    def report_count(
        self,
        stage: str,
        completed: int,
        total: int,
        message: str | None = None,
    ) -> int:
        if completed < 0 or total < 0 or completed > total:
            raise ValueError("Invalid completed/total progress")
        stage_progress = 100 if total == 0 else round(100 * completed / total)
        return self.report(stage, stage_progress, message)
