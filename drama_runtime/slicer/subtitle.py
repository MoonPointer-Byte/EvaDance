from __future__ import annotations

from pathlib import Path

from slicer.models import EpisodeSubtitle
from slicer.subtitle_gen.pipeline import SubtitlePipeline, SubtitlePipelineResult
from slicer.subtitle_gen.srt_utils import parse_srt


def load_original_srt(episode: int, srt_path: Path) -> EpisodeSubtitle:
    lines = parse_srt(srt_path)
    return EpisodeSubtitle(
        episode=episode,
        lines=lines,
        subtitle_missing=False,
        subtitle_source="original",
    )


def generate_or_load_subtitle(
    *,
    episode: int,
    video_path: Path,
    srt_path: Path | None,
    pipeline: SubtitlePipeline,
) -> SubtitlePipelineResult | EpisodeSubtitle:
    if srt_path and srt_path.exists():
        return load_original_srt(episode, srt_path)
    return pipeline.process_video(episode=episode, video_path=video_path)
