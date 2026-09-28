from __future__ import annotations

import json
import hashlib
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from slicer.atomic_io import atomic_write_json
from slicer.coherence import load_coherence_settings, run_coherence_stage
from slicer.detect_stage import run_detect_stage
from slicer.episode_discovery import collect_episode_videos
from slicer.llm_client import LLMClient
from slicer.models import EpisodeSubtitle
from slicer.poster_frame import load_poster_frame_settings, run_poster_frame_stage
from slicer.preprocess import load_preprocess_settings, preprocess_batch
from slicer.render import load_render_settings, run_render_stage
from slicer.state import mark_stage_completed, mark_stage_failed, mark_stage_paused, mark_stage_progress, mark_stage_running
from slicer.subtitle_alignment import (
    SRTAlignmentReport,
    SRTAlignmentSample,
    render_srt_alignment_report,
    unchecked_srt_alignment_report,
    validate_srt_ocr_alignment,
)
from slicer.subtitle_gen.pipeline import SubtitlePipeline, SubtitlePipelineResult
from slicer.subtitle_gen.settings import SubtitleGenSettings, load_settings as load_subtitle_settings
from slicer.subtitle_gen.srt_utils import parse_srt, write_srt
from slicer.variant_generator import load_variant_settings, run_variant_stage
from web.backend.services import materialize_workbench_rule_library
from web.backend.storage_paths import drama_config_path


class ProcessRequestError(RuntimeError):
    pass


class TaskPaused(RuntimeError):
    pass


@dataclass
class UploadedSubtitleLoadResult:
    count: int
    alignment_reports: list[SRTAlignmentReport]
    regenerated: int

    @property
    def warning_count(self) -> int:
        return sum(1 for report in self.alignment_reports if report.status in {"warning", "fail"})

    @property
    def unchecked_count(self) -> int:
        return sum(1 for report in self.alignment_reports if report.status == "unchecked")

    @property
    def misaligned_count(self) -> int:
        return sum(1 for report in self.alignment_reports if report.status == "fail")

    @property
    def episodes(self) -> list[int]:
        return sorted({report.episode for report in self.alignment_reports})


def run_preprocess_job(
    *,
    project_id: str,
    input_root: Path = Path("data/input"),
    outputs_root: Path = Path("outputs"),
    config_path: Path | None = None,
    force: bool = False,
    task_id: str | None = None,
) -> None:
    config_path = config_path or drama_config_path("settings.yaml")
    input_dir = input_root / project_id
    project_dir = outputs_root / project_id
    preprocess_dir = project_dir / "preprocess"
    state_path = project_dir / "state.json"
    _run_preprocess_stage(
        project_id=project_id,
        input_dir=input_dir,
        preprocess_dir=preprocess_dir,
        state_path=state_path,
        config_path=config_path,
        force=force,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
    )


def run_subtitle_job(
    *,
    project_id: str,
    input_root: Path = Path("data/input"),
    outputs_root: Path = Path("outputs"),
    config_path: Path | None = None,
    force: bool = False,
    task_id: str | None = None,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    config_path = config_path or drama_config_path("settings.yaml")
    input_dir = input_root / project_id
    project_dir = outputs_root / project_id
    preprocess_dir = project_dir / "preprocess"
    subtitle_dir = project_dir / "episode_subtitles"
    state_path = project_dir / "state.json"
    normalized_dir = preprocess_dir / "normalized"
    video_meta_path = normalized_dir / "video_meta.json"

    # Subtitle-only jobs need decodable audio/video, not a fully normalized
    # x264 copy.  The old path transcoded every episode with the `slow` preset
    # before Whisper could start, which dominated multi-episode batch time.
    # Reuse normalized media when it already exists; otherwise read uploads
    # directly.  A later full-pipeline job still performs preprocessing before
    # detection/rendering and will keep these completed subtitles.
    video_dir = normalized_dir if normalized_dir.exists() and video_meta_path.exists() else input_dir
    _raise_if_paused(project_dir / "task_control.json", task_id)
    _run_subtitle_stage(
        project_id=project_id,
        input_dir=input_dir,
        video_dir=video_dir,
        subtitle_dir=subtitle_dir,
        work_dir=project_dir / "subtitle_work",
        state_path=state_path,
        config_path=config_path,
        force=force,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        progress_callback=progress_callback,
    )


def run_full_pipeline_job(
    *,
    project_id: str,
    input_root: Path = Path("data/input"),
    outputs_root: Path = Path("outputs"),
    config_path: Path | None = None,
    force: bool = False,
    render_limit: int | None = None,
    min_clip_duration_sec: float | None = None,
    target_clip_count: int | None = None,
    rule_library_id: str | None = None,
    hook_usage_limits: dict[str, int] | None = None,
    breakpoint_usage_limit: int | None = None,
    only_auto_pass: bool = False,
    task_id: str | None = None,
    progress_callback: Callable[[str, int, str | None], None] | None = None,
) -> None:
    config_path = config_path or drama_config_path("settings.yaml")
    input_dir = input_root / project_id
    project_dir = outputs_root / project_id
    preprocess_dir = project_dir / "preprocess"
    subtitle_dir = project_dir / "episode_subtitles"
    detect_dir = project_dir / "detect"
    poster_dir = project_dir / "poster"
    coherence_dir = project_dir / "coherence"
    variant_dir = project_dir / "variant"
    state_path = project_dir / "state.json"
    normalized_dir = preprocess_dir / "normalized"
    video_meta_path = normalized_dir / "video_meta.json"
    rule_paths = _prepare_project_rule_files(project_dir=project_dir, rule_library_id=rule_library_id)

    def stage_progress(stage: str) -> Callable[[int], None] | None:
        if progress_callback is None:
            return None
        return lambda progress: progress_callback(stage, progress, f"{stage} {progress}%")

    _run_preprocess_stage(
        project_id=project_id,
        input_dir=input_dir,
        preprocess_dir=preprocess_dir,
        state_path=state_path,
        config_path=config_path,
        force=force,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        overall_completed=False,
        progress_callback=stage_progress("preprocess"),
    )
    _raise_if_paused(project_dir / "task_control.json", task_id)
    _run_subtitle_stage(
        project_id=project_id,
        input_dir=input_dir,
        video_dir=normalized_dir,
        subtitle_dir=subtitle_dir,
        work_dir=project_dir / "subtitle_work",
        state_path=state_path,
        config_path=config_path,
        force=force,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        overall_completed=False,
        progress_callback=stage_progress("subtitle"),
    )
    _raise_if_paused(project_dir / "task_control.json", task_id)
    _run_detect_stage(
        project_id=project_id,
        subtitle_dir=subtitle_dir,
        output_dir=detect_dir,
        state_path=state_path,
        hook_rules_path=rule_paths["hook_rules_path"],
        breakpoint_rules_path=rule_paths["breakpoint_rules_path"],
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        overall_completed=False,
        progress_callback=stage_progress("detect"),
    )
    _raise_if_paused(project_dir / "task_control.json", task_id)
    _run_poster_stage(
        project_id=project_id,
        video_dir=normalized_dir,
        output_dir=poster_dir,
        state_path=state_path,
        config_path=config_path,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        overall_completed=False,
        progress_callback=stage_progress("poster"),
    )
    _raise_if_paused(project_dir / "task_control.json", task_id)
    _run_coherence_stage(
        project_id=project_id,
        subtitle_dir=subtitle_dir,
        detect_dir=detect_dir,
        output_dir=coherence_dir,
        state_path=state_path,
        config_path=config_path,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        overall_completed=False,
        progress_callback=stage_progress("coherence"),
    )
    _raise_if_paused(project_dir / "task_control.json", task_id)
    _run_variant_stage(
        project_id=project_id,
        detect_dir=detect_dir,
        poster_dir=poster_dir,
        coherence_dir=coherence_dir,
        video_meta_path=video_meta_path,
        output_dir=variant_dir,
        state_path=state_path,
        config_path=config_path,
        target_clip_count=target_clip_count if target_clip_count is not None else render_limit,
        min_clip_duration_sec=min_clip_duration_sec,
        hook_usage_limits=hook_usage_limits,
        breakpoint_usage_limit=breakpoint_usage_limit,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        overall_completed=False,
        progress_callback=stage_progress("variant"),
    )
    _raise_if_paused(project_dir / "task_control.json", task_id)
    review_manifest = variant_dir / "review_manifest.json"
    if review_manifest.exists():
        shutil.copy2(review_manifest, project_dir / "review_manifest.json")
    _run_render_stage(
        project_id=project_id,
        subtitle_dir=subtitle_dir,
        video_meta_path=video_meta_path,
        clip_recipes_path=variant_dir / "clip_recipes.json",
        output_dir=project_dir,
        state_path=state_path,
        config_path=config_path,
        force=force,
        render_limit=render_limit,
        target_clip_count=target_clip_count,
        min_clip_duration_sec=min_clip_duration_sec,
        only_auto_pass=only_auto_pass,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        progress_callback=stage_progress("render"),
    )


def run_refresh_clips_job(
    *,
    project_id: str,
    input_root: Path = Path("data/input"),
    outputs_root: Path = Path("outputs"),
    config_path: Path | None = None,
    force: bool = True,
    render_limit: int | None = None,
    min_clip_duration_sec: float | None = None,
    target_clip_count: int | None = None,
    rule_library_id: str | None = None,
    hook_usage_limits: dict[str, int] | None = None,
    breakpoint_usage_limit: int | None = None,
    only_auto_pass: bool = False,
    task_id: str | None = None,
) -> None:
    config_path = config_path or drama_config_path("settings.yaml")
    _ = input_root
    project_dir = outputs_root / project_id
    preprocess_dir = project_dir / "preprocess"
    subtitle_dir = project_dir / "episode_subtitles"
    detect_dir = project_dir / "detect"
    poster_dir = project_dir / "poster"
    coherence_dir = project_dir / "coherence"
    variant_dir = project_dir / "variant"
    state_path = project_dir / "state.json"
    normalized_dir = preprocess_dir / "normalized"
    video_meta_path = normalized_dir / "video_meta.json"
    rule_paths = _prepare_project_rule_files(project_dir=project_dir, rule_library_id=rule_library_id)

    missing_error = _refresh_input_error(normalized_dir=normalized_dir, video_meta_path=video_meta_path, subtitle_dir=subtitle_dir)
    if missing_error:
        mark_stage_failed(state_path, drama_id=project_id, stage="detect", error=missing_error)
        raise ProcessRequestError(missing_error)

    _raise_if_paused(project_dir / "task_control.json", task_id)
    _run_detect_stage(
        project_id=project_id,
        subtitle_dir=subtitle_dir,
        output_dir=detect_dir,
        state_path=state_path,
        hook_rules_path=rule_paths["hook_rules_path"],
        breakpoint_rules_path=rule_paths["breakpoint_rules_path"],
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        overall_completed=False,
    )
    _raise_if_paused(project_dir / "task_control.json", task_id)
    _run_poster_stage(
        project_id=project_id,
        video_dir=normalized_dir,
        output_dir=poster_dir,
        state_path=state_path,
        config_path=config_path,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        overall_completed=False,
    )
    _raise_if_paused(project_dir / "task_control.json", task_id)
    _run_coherence_stage(
        project_id=project_id,
        subtitle_dir=subtitle_dir,
        detect_dir=detect_dir,
        output_dir=coherence_dir,
        state_path=state_path,
        config_path=config_path,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        overall_completed=False,
    )
    _raise_if_paused(project_dir / "task_control.json", task_id)
    _run_variant_stage(
        project_id=project_id,
        detect_dir=detect_dir,
        poster_dir=poster_dir,
        coherence_dir=coherence_dir,
        video_meta_path=video_meta_path,
        output_dir=variant_dir,
        state_path=state_path,
        config_path=config_path,
        target_clip_count=target_clip_count if target_clip_count is not None else render_limit,
        min_clip_duration_sec=min_clip_duration_sec,
        hook_usage_limits=hook_usage_limits,
        breakpoint_usage_limit=breakpoint_usage_limit,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
        overall_completed=False,
    )
    _raise_if_paused(project_dir / "task_control.json", task_id)
    review_manifest = variant_dir / "review_manifest.json"
    if review_manifest.exists():
        shutil.copy2(review_manifest, project_dir / "review_manifest.json")
    _run_render_stage(
        project_id=project_id,
        subtitle_dir=subtitle_dir,
        video_meta_path=video_meta_path,
        clip_recipes_path=variant_dir / "clip_recipes.json",
        output_dir=project_dir,
        state_path=state_path,
        config_path=config_path,
        force=force,
        render_limit=render_limit,
        target_clip_count=target_clip_count,
        min_clip_duration_sec=min_clip_duration_sec,
        only_auto_pass=only_auto_pass,
        pause_control_path=project_dir / "task_control.json",
        task_id=task_id,
    )


def _run_preprocess_stage(
    *,
    project_id: str,
    input_dir: Path,
    preprocess_dir: Path,
    state_path: Path,
    config_path: Path,
    force: bool,
    pause_control_path: Path | None = None,
    task_id: str | None = None,
    overall_completed: bool = True,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    videos = collect_episode_videos(input_folder=input_dir, include_trimmed=False)
    mark_stage_running(
        state_path,
        drama_id=project_id,
        stage="preprocess",
        message=f"Preprocessing {len(videos)} episode(s)",
    )
    try:
        _raise_if_paused(pause_control_path, task_id)
        if not videos:
            raise ProcessRequestError("No episode videos found in upload folder")
        settings = load_preprocess_settings(config_path)
        results = preprocess_batch(
            videos=videos,
            output_dir=preprocess_dir,
            settings=settings,
            force=force,
            pause_check=lambda: _raise_if_paused(pause_control_path, task_id),
            progress_callback=lambda completed, total: _update_preprocess_progress(
                state_path=state_path,
                project_id=project_id,
                project_dir=state_path.parent,
                task_id=task_id,
                completed=completed,
                total=total,
                progress_callback=progress_callback,
            ),
        )
        mark_stage_completed(
            state_path,
            drama_id=project_id,
            stage="preprocess",
            message=f"Preprocessed {len(results)} episode(s)",
            artifacts={
                "manifest": preprocess_dir / "preprocess_manifest.json",
                "video_meta": preprocess_dir / "normalized" / "video_meta.json",
                "normalized_dir": preprocess_dir / "normalized",
            },
            metrics={"episodes": len(results)},
            overall_completed=overall_completed,
        )
    except TaskPaused:
        mark_stage_paused(state_path, drama_id=project_id, stage="preprocess")
        raise
    except Exception as exc:
        mark_stage_failed(state_path, drama_id=project_id, stage="preprocess", error=str(exc))
        raise


def _run_subtitle_stage(
    *,
    project_id: str,
    input_dir: Path,
    video_dir: Path,
    subtitle_dir: Path,
    work_dir: Path,
    state_path: Path,
    config_path: Path,
    force: bool = False,
    pause_control_path: Path | None = None,
    task_id: str | None = None,
    overall_completed: bool = True,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    project_dir = state_path.parent
    mark_stage_running(state_path, drama_id=project_id, stage="subtitle", message="Preparing episode subtitles")
    try:
        _raise_if_paused(pause_control_path, task_id)
        settings = load_subtitle_settings(config_path)
        videos = collect_episode_videos(input_folder=video_dir, include_trimmed=False)
        uploaded_srt_paths = _collect_uploaded_srts(input_dir)
        uploaded_result: UploadedSubtitleLoadResult | None = None
        if uploaded_srt_paths:
            uploaded_result = _materialize_uploaded_subtitles(
                uploaded_srt_paths,
                subtitle_dir,
                video_dir=video_dir,
                work_dir=work_dir,
                settings=settings,
                llm_client=LLMClient.from_env() if settings.use_llm_merge and settings.regenerate_on_misalign else None,
                pause_check=lambda: _raise_if_paused(pause_control_path, task_id),
            )
        if not videos:
            if uploaded_result and uploaded_result.count:
                message = f"Loaded {uploaded_result.count} uploaded subtitle file(s)"
                mark_stage_completed(
                    state_path,
                    drama_id=project_id,
                    stage="subtitle",
                    message=message,
                    artifacts={"subtitle_dir": subtitle_dir, "summary": subtitle_dir / "summary_report.md"},
                    metrics={
                        "episodes": uploaded_result.count,
                        "uploaded": uploaded_result.count,
                        "generated": uploaded_result.regenerated,
                        "source": "uploaded_srt",
                    },
                    overall_completed=overall_completed,
                )
                if progress_callback:
                    progress_callback(100)
                return
            raise ProcessRequestError("No valid uploaded SRT files and no videos found for subtitle generation")

        total = len(videos)
        completed = 0
        uploaded = 0
        skipped = 0
        generated = 0
        skipped_episodes: list[int] = []
        uploaded_episodes = set(uploaded_result.episodes if uploaded_result else [])
        mark_stage_progress(
            state_path,
            drama_id=project_id,
            stage="subtitle",
            progress=0,
            message=f"准备生成字幕：0/{total}",
        )
        if progress_callback:
            progress_callback(0)
        _update_running_task_record(project_dir, task_id, message=f"准备生成字幕：0/{total}")

        llm_client = LLMClient.from_env() if settings.use_llm_merge else None
        pipeline = SubtitlePipeline(
            settings=settings,
            work_root=work_dir,
            output_root=subtitle_dir,
            llm_client=llm_client,
            require_ocr=False,
        )
        results: list[SubtitlePipelineResult] = []
        for episode, video_path in videos:
            _raise_if_paused(pause_control_path, task_id)
            if episode in uploaded_episodes and _episode_subtitle_complete(subtitle_dir, episode):
                completed += 1
                uploaded += 1
                skipped_episodes.append(episode)
                message = f"使用上传字幕 EP{episode:02d}：{completed}/{total}"
                _update_subtitle_progress(
                    state_path=state_path,
                    project_id=project_id,
                    project_dir=project_dir,
                    task_id=task_id,
                    completed=completed,
                    total=total,
                    message=message,
                    progress_callback=progress_callback,
                )
                continue
            if not force and _episode_subtitle_complete(subtitle_dir, episode):
                completed += 1
                skipped += 1
                skipped_episodes.append(episode)
                message = f"已存在字幕，跳过 EP{episode:02d}：{completed}/{total}"
                _update_subtitle_progress(
                    state_path=state_path,
                    project_id=project_id,
                    project_dir=project_dir,
                    task_id=task_id,
                    completed=completed,
                    total=total,
                    message=message,
                    progress_callback=progress_callback,
                )
                continue
            message = f"正在生成字幕 EP{episode:02d}：{completed + 1}/{total}"
            _update_subtitle_progress(
                state_path=state_path,
                project_id=project_id,
                project_dir=project_dir,
                task_id=task_id,
                completed=completed,
                total=total,
                message=message,
                progress_callback=progress_callback,
            )
            results.append(
                pipeline.process_video(
                    episode=episode,
                    video_path=video_path,
                    pause_check=lambda: _raise_if_paused(pause_control_path, task_id),
                )
            )
            completed += 1
            generated += 1
            message = f"已生成字幕 EP{episode:02d}：{completed}/{total}"
            _update_subtitle_progress(
                state_path=state_path,
                project_id=project_id,
                project_dir=project_dir,
                task_id=task_id,
                completed=completed,
                total=total,
                message=message,
                progress_callback=progress_callback,
            )
            _raise_if_paused(pause_control_path, task_id)

        missing_episodes = [episode for episode, _path in videos if not _episode_subtitle_complete(subtitle_dir, episode)]
        if missing_episodes:
            raise ProcessRequestError(f"Subtitle generation incomplete; missing episodes: {missing_episodes[:10]}")

        _write_generated_subtitle_summary(
            subtitle_dir,
            results,
            skipped_episodes=skipped_episodes,
            uploaded_episodes=uploaded_episodes,
        )
        needs_review = _existing_subtitle_review_count(subtitle_dir)
        message = f"字幕生成完成：上传 {uploaded} 集，新生成 {generated} 集，跳过已存在 {skipped} 集"
        mark_stage_completed(
            state_path,
            drama_id=project_id,
            stage="subtitle",
            message=message,
            artifacts={"subtitle_dir": subtitle_dir, "summary": subtitle_dir / "summary_report.md"},
            metrics={
                "episodes": total,
                "uploaded": uploaded,
                "generated": generated,
                "skipped": skipped,
                "needs_review": needs_review,
                "source": "uploaded_srt_and_whisper_ocr" if uploaded else "whisper_ocr",
                "alignment_warnings": uploaded_result.warning_count if uploaded_result else 0,
                "alignment_unchecked": uploaded_result.unchecked_count if uploaded_result else 0,
                "subtitle_offset_warning": uploaded_result.misaligned_count if uploaded_result else 0,
                "regenerated_on_misalign": uploaded_result.regenerated if uploaded_result else 0,
            },
            overall_completed=overall_completed,
        )
        if progress_callback:
            progress_callback(100)
    except TaskPaused:
        mark_stage_paused(state_path, drama_id=project_id, stage="subtitle")
        raise
    except Exception as exc:
        mark_stage_failed(state_path, drama_id=project_id, stage="subtitle", error=str(exc))
        raise


def _run_detect_stage(
    *,
    project_id: str,
    subtitle_dir: Path,
    output_dir: Path,
    state_path: Path,
    hook_rules_path: Path | None = None,
    breakpoint_rules_path: Path | None = None,
    pause_control_path: Path | None = None,
    task_id: str | None = None,
    overall_completed: bool = True,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    hook_rules_path = hook_rules_path or drama_config_path("rules/hook_rules.yaml")
    breakpoint_rules_path = breakpoint_rules_path or drama_config_path("rules/breakpoint_rules.yaml")
    mark_stage_running(state_path, drama_id=project_id, stage="detect", message="Detecting hooks and breakpoints")
    if progress_callback:
        progress_callback(0)
    try:
        _raise_if_paused(pause_control_path, task_id)
        result = run_detect_stage(
            subtitle_dir=subtitle_dir,
            output_dir=output_dir,
            hook_rules_path=hook_rules_path,
            breakpoint_rules_path=breakpoint_rules_path,
            pause_check=lambda: _raise_if_paused(pause_control_path, task_id),
        )
        mark_stage_completed(
            state_path,
            drama_id=project_id,
            stage="detect",
            message=f"Detected {len(result.hooks)} hooks and {len(result.breakpoints)} breakpoints",
            artifacts={
                "hooks": output_dir / "hook_candidates.json",
                "breakpoints": output_dir / "breakpoint_candidates.json",
                "summary": output_dir / "detect_summary.md",
            },
            metrics={"hooks": len(result.hooks), "breakpoints": len(result.breakpoints)},
            overall_completed=overall_completed,
        )
        if progress_callback:
            progress_callback(100)
    except TaskPaused:
        mark_stage_paused(state_path, drama_id=project_id, stage="detect")
        raise
    except Exception as exc:
        mark_stage_failed(state_path, drama_id=project_id, stage="detect", error=str(exc))
        raise


def _prepare_project_rule_files(*, project_dir: Path, rule_library_id: str | None) -> dict[str, Path]:
    if not rule_library_id:
        return {
            "hook_rules_path": drama_config_path("rules/hook_rules.yaml"),
            "breakpoint_rules_path": drama_config_path("rules/breakpoint_rules.yaml"),
        }
    meta = materialize_workbench_rule_library(
        library_id=rule_library_id,
        output_dir=project_dir / "runtime_rules",
    )
    return {
        "hook_rules_path": Path(str(meta["hook_rules_path"])),
        "breakpoint_rules_path": Path(str(meta["breakpoint_rules_path"])),
    }


def _run_poster_stage(
    *,
    project_id: str,
    video_dir: Path,
    output_dir: Path,
    state_path: Path,
    config_path: Path,
    pause_control_path: Path | None = None,
    task_id: str | None = None,
    overall_completed: bool = True,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    mark_stage_running(state_path, drama_id=project_id, stage="poster", message="Detecting poster/title cards")
    if progress_callback:
        progress_callback(0)
    try:
        _raise_if_paused(pause_control_path, task_id)
        result = run_poster_frame_stage(
            video_dir=video_dir,
            output_dir=output_dir,
            settings=load_poster_frame_settings(config_path),
            pause_check=lambda: _raise_if_paused(pause_control_path, task_id),
        )
        detected = sum(1 for item in result.segments if item.should_skip)
        mark_stage_completed(
            state_path,
            drama_id=project_id,
            stage="poster",
            message=f"Detected {detected}/{len(result.segments)} poster segments",
            artifacts={
                "segments": output_dir / "poster_segments.json",
                "summary": output_dir / "poster_summary.md",
                "samples_dir": output_dir / "samples",
            },
            metrics={"episodes": len(result.segments), "detected": detected},
            overall_completed=overall_completed,
        )
        if progress_callback:
            progress_callback(100)
    except TaskPaused:
        mark_stage_paused(state_path, drama_id=project_id, stage="poster")
        raise
    except Exception as exc:
        mark_stage_failed(state_path, drama_id=project_id, stage="poster", error=str(exc))
        raise


def _run_coherence_stage(
    *,
    project_id: str,
    subtitle_dir: Path,
    detect_dir: Path,
    output_dir: Path,
    state_path: Path,
    config_path: Path,
    pause_control_path: Path | None = None,
    task_id: str | None = None,
    overall_completed: bool = True,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    mark_stage_running(state_path, drama_id=project_id, stage="coherence", message="Checking story coherence")
    if progress_callback:
        progress_callback(0)
    try:
        _raise_if_paused(pause_control_path, task_id)
        settings = load_coherence_settings(config_path)
        result = run_coherence_stage(
            subtitle_dir=subtitle_dir,
            hook_candidates_path=detect_dir / "hook_candidates.json",
            breakpoint_candidates_path=detect_dir / "breakpoint_candidates.json",
            output_dir=output_dir,
            settings=settings,
            llm_client=LLMClient.from_env(),
            pause_check=lambda: _raise_if_paused(pause_control_path, task_id),
        )
        needs_review = sum(1 for item in result.checks if item.review_status == "needs_review")
        mark_stage_completed(
            state_path,
            drama_id=project_id,
            stage="coherence",
            message=f"Checked {len(result.checks)} episode pair(s)",
            artifacts={
                "story_tags": output_dir / "episode_story_tags.json",
                "checks": output_dir / "coherence_checks.json",
                "summary": output_dir / "coherence_summary.md",
                "cache": output_dir / settings.cache_filename,
            },
            metrics={
                "story_tags": len(result.story_tags),
                "checks": len(result.checks),
                "needs_review": needs_review,
            },
            overall_completed=overall_completed,
        )
        if progress_callback:
            progress_callback(100)
    except TaskPaused:
        mark_stage_paused(state_path, drama_id=project_id, stage="coherence")
        raise
    except Exception as exc:
        mark_stage_failed(state_path, drama_id=project_id, stage="coherence", error=str(exc))
        raise


def _run_variant_stage(
    *,
    project_id: str,
    detect_dir: Path,
    poster_dir: Path,
    coherence_dir: Path,
    video_meta_path: Path,
    output_dir: Path,
    state_path: Path,
    config_path: Path,
    target_clip_count: int | None = None,
    min_clip_duration_sec: float | None = None,
    hook_usage_limits: dict[str, int] | None = None,
    breakpoint_usage_limit: int | None = None,
    pause_control_path: Path | None = None,
    task_id: str | None = None,
    overall_completed: bool = True,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    mark_stage_running(state_path, drama_id=project_id, stage="variant", message="Generating clip variants")
    if progress_callback:
        progress_callback(0)
    try:
        _raise_if_paused(pause_control_path, task_id)
        result = run_variant_stage(
            hook_candidates_path=detect_dir / "hook_candidates.json",
            breakpoint_candidates_path=detect_dir / "breakpoint_candidates.json",
            coherence_checks_path=coherence_dir / "coherence_checks.json",
            poster_segments_path=poster_dir / "poster_segments.json",
            video_meta_path=video_meta_path,
            output_dir=output_dir,
            settings=load_variant_settings(config_path),
            target_clip_count=target_clip_count,
            min_clip_duration_sec=min_clip_duration_sec,
            hook_usage_limits=hook_usage_limits,
            breakpoint_usage_limit=breakpoint_usage_limit,
            pause_check=lambda: _raise_if_paused(pause_control_path, task_id),
        )
        needs_review = sum(1 for item in result.recipes if item.review_status == "needs_review")
        generation = result.review_manifest.get("generation", {})
        shortfall_count = int(generation.get("shortfall_count") or 0)
        target_count = generation.get("target_clip_count")
        message = f"Generated {len(result.recipes)} clip recipe(s)"
        if target_count:
            message = f"Generated {len(result.recipes)}/{target_count} clip recipe(s)"
            if shortfall_count:
                message = f"{message}; shortfall {shortfall_count}: {generation.get('shortfall_reason') or 'unknown'}"
        mark_stage_completed(
            state_path,
            drama_id=project_id,
            stage="variant",
            message=message,
            artifacts={
                "recipes": output_dir / "clip_recipes.json",
                "review_manifest": output_dir / "review_manifest.json",
                "summary": output_dir / "variant_summary.md",
            },
            metrics={
                "recipes": len(result.recipes),
                "needs_review": needs_review,
                "target_material_count": target_count,
                "target_clip_count": target_count,
                "min_clip_duration_sec": result.review_manifest.get("quality", {}).get("min_clip_duration_sec", 0),
                "shortfall_count": shortfall_count,
                "shortfall_reason": generation.get("shortfall_reason") or "",
            },
            overall_completed=overall_completed,
        )
        if progress_callback:
            progress_callback(100)
    except TaskPaused:
        mark_stage_paused(state_path, drama_id=project_id, stage="variant")
        raise
    except Exception as exc:
        mark_stage_failed(state_path, drama_id=project_id, stage="variant", error=str(exc))
        raise


def _run_render_stage(
    *,
    project_id: str,
    subtitle_dir: Path,
    video_meta_path: Path,
    clip_recipes_path: Path,
    output_dir: Path,
    state_path: Path,
    config_path: Path,
    force: bool,
    render_limit: int | None,
    target_clip_count: int | None = None,
    min_clip_duration_sec: float | None = None,
    only_auto_pass: bool,
    pause_control_path: Path | None = None,
    task_id: str | None = None,
    overall_completed: bool = True,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    mark_stage_running(state_path, drama_id=project_id, stage="render", message="Rendering clip outputs")
    if progress_callback:
        progress_callback(0)
    try:
        _raise_if_paused(pause_control_path, task_id)
        settings = load_render_settings(config_path).model_copy(update={"burn_subtitles": False})
        variant_settings = load_variant_settings(config_path)
        effective_target = target_clip_count if target_clip_count is not None else render_limit
        if effective_target is None:
            effective_target = variant_settings.target_clip_count
        effective_min_duration = (
            min_clip_duration_sec
            if min_clip_duration_sec is not None
            else variant_settings.min_clip_duration_sec
        )
        result = run_render_stage(
            clip_recipes_path=clip_recipes_path,
            subtitle_dir=subtitle_dir,
            video_meta_path=video_meta_path,
            output_dir=output_dir,
            settings=settings,
            target_clip_count=effective_target,
            min_clip_duration_sec=effective_min_duration,
            only_auto_pass=only_auto_pass,
            force=force,
            pause_check=lambda: _raise_if_paused(pause_control_path, task_id),
            progress_callback=lambda completed, total: progress_callback(
                round(100 * completed / max(total, 1))
            ) if progress_callback else None,
        )
        warnings = sum(1 for item in result.rendered if item.warnings)
        mark_stage_completed(
            state_path,
            drama_id=project_id,
            stage="render",
            message=(
                f"Rendered {len(result.rendered)}/{result.target_clip_count} clip(s); shortfall {result.shortfall_count}"
                if result.target_clip_count is not None
                else f"Rendered {len(result.rendered)} clip(s)"
            ),
            artifacts={
                "manifest": output_dir / "render_manifest.json",
                "quality": output_dir / "render_quality.json",
                "summary": output_dir / "render_summary.md",
                "clips_dir": output_dir / "clips",
            },
            metrics={
                "rendered": len(result.rendered),
                "warnings": warnings,
                "target_clip_count": result.target_clip_count,
                "shortfall_count": result.shortfall_count,
                "rejected_short_count": len(result.rejected_short_recipe_ids),
                "min_clip_duration_sec": effective_min_duration,
                "burn_subtitles": False,
                "output_preset": settings.output_preset,
                "target_resolution": (
                    f"{settings.target_width}x{settings.target_height}"
                    if settings.target_width and settings.target_height
                    else "source"
                ),
            },
            overall_completed=overall_completed,
        )
        if progress_callback:
            progress_callback(100)
    except TaskPaused:
        mark_stage_paused(state_path, drama_id=project_id, stage="render")
        raise
    except Exception as exc:
        mark_stage_failed(state_path, drama_id=project_id, stage="render", error=str(exc))
        raise


def _collect_uploaded_srts(input_dir: Path) -> list[tuple[int, Path]]:
    from slicer.episode_discovery import episode_from_name, is_sidecar_file

    items: dict[int, Path] = {}
    for path in sorted(input_dir.glob("*.srt")):
        if is_sidecar_file(path):
            continue
        episode = episode_from_name(path.name)
        if episode is not None:
            items.setdefault(episode, path)
    return sorted(items.items())


def _materialize_uploaded_subtitles(
    uploaded_srt_paths: list[tuple[int, Path]],
    subtitle_dir: Path,
    *,
    video_dir: Path,
    work_dir: Path,
    settings: SubtitleGenSettings,
    llm_client: LLMClient | None = None,
    pause_check: Callable[[], None] | None = None,
) -> UploadedSubtitleLoadResult:
    subtitle_dir.mkdir(parents=True, exist_ok=True)
    videos_by_episode = dict(collect_episode_videos(input_folder=video_dir, include_trimmed=False))
    rows: list[str] = [
        "# 上传 SRT 字幕摘要",
        "",
        "| 集数 | 字幕行 | OCR 状态 | OCR 可读 | 平均相似度 | 动作 | 来源 SRT | 输出 SRT |",
        "|---:|---:|---|---:|---:|---|---|---|",
    ]
    count = 0
    regenerated = 0
    reports: list[SRTAlignmentReport] = []
    pipeline: SubtitlePipeline | None = None
    for episode, source_path in uploaded_srt_paths:
        if pause_check:
            pause_check()
        try:
            lines = parse_srt(source_path)
        except (OSError, UnicodeError, ValueError):
            lines = []
        if not lines:
            continue
        ep_name = f"ep{episode:02d}"
        output_dir = subtitle_dir / ep_name
        output_srt = output_dir / f"{ep_name}.srt"
        output_json = output_dir / f"{ep_name}.json"
        fingerprint = hashlib.sha256(source_path.read_bytes()).hexdigest()
        video_path = videos_by_episode.get(episode)
        video_signature = [str(video_path), video_path.stat().st_size, video_path.stat().st_mtime_ns] if video_path else None
        cache_context = {"video": video_signature, "settings": settings.model_dump(mode="json")}
        cache_path = output_dir / "uploaded_source.json"
        if _episode_subtitle_complete(subtitle_dir, episode) and cache_path.exists():
            try:
                cache = json.loads(cache_path.read_text())
                if (cache["source_sha256"] == fingerprint
                        and cache.get("context") == cache_context
                        and cache["srt_sha256"] == hashlib.sha256(output_srt.read_bytes()).hexdigest()
                        and cache["json_sha256"] == hashlib.sha256(output_json.read_bytes()).hexdigest()):
                    report = cache["report"]
                    report["samples"] = [SRTAlignmentSample(**s) for s in report["samples"]]
                    reports.append(SRTAlignmentReport(**report))
                    count += 1
                    regenerated += int(cache.get("regenerated", False))
                    rows.append(f"| {episode:02d} | {len(lines)} | cached | | | 已复用完整字幕 | `{source_path.name}` | `{output_srt.name}` |")
                    continue
            except (OSError, ValueError, KeyError, TypeError):
                pass

        video_path = videos_by_episode.get(episode)
        if video_path is None:
            alignment_report = unchecked_srt_alignment_report(
                episode=episode,
                line_count=len(lines),
                note="未找到该集预处理视频，已跳过上传 SRT 的 OCR 对齐校验。",
            )
        else:
            alignment_report = validate_srt_ocr_alignment(
                episode=episode,
                video_path=video_path,
                srt_lines=lines,
                settings=settings,
                work_dir=work_dir / "uploaded_srt_alignment" / ep_name,
            )
        reports.append(alignment_report)
        _write_json(output_dir / f"{ep_name}_srt_alignment.json", alignment_report.to_dict())
        (output_dir / f"{ep_name}_srt_alignment.md").write_text(
            render_srt_alignment_report(alignment_report),
            encoding="utf-8",
        )

        if alignment_report.should_regenerate and settings.regenerate_on_misalign and video_path is not None:
            if pipeline is None:
                pipeline = SubtitlePipeline(
                    settings=settings,
                    work_root=work_dir,
                    output_root=subtitle_dir,
                    llm_client=llm_client,
                    require_ocr=False,
                )
            generated = pipeline.process_video(episode=episode, video_path=video_path, pause_check=pause_check)
            rows.append(
                f"| {episode:02d} | {len(lines)} | {alignment_report.status} | "
                f"{alignment_report.readable_ocr_count}/{alignment_report.sampled_count} | "
                f"{alignment_report.avg_similarity:.2f} | 已重生成 | `{source_path.name}` | "
                f"`{generated.final_srt_path.relative_to(subtitle_dir)}` |"
            )
            regenerated += 1
            count += 1
            _write_json(cache_path, {"source_sha256": fingerprint, "context": cache_context, "regenerated": True,
                "srt_sha256": hashlib.sha256(output_srt.read_bytes()).hexdigest(),
                "json_sha256": hashlib.sha256(output_json.read_bytes()).hexdigest(), "report": alignment_report.to_dict()})
            continue

        write_srt(lines, output_srt)
        episode_subtitle = EpisodeSubtitle(
            episode=episode,
            lines=lines,
            subtitle_missing=False,
            subtitle_source="original",
        )
        _write_json(output_json, episode_subtitle.model_dump())
        _write_json(cache_path, {"source_sha256": fingerprint, "context": cache_context,
            "srt_sha256": hashlib.sha256(output_srt.read_bytes()).hexdigest(),
            "json_sha256": hashlib.sha256(output_json.read_bytes()).hexdigest(),
            "report": alignment_report.to_dict()})
        if alignment_report.status == "pass":
            action = "使用上传 SRT"
        elif alignment_report.status == "fail":
            action = "保留上传 SRT，需人工复核"
        else:
            action = "保留上传 SRT，建议抽查"
        rows.append(
            f"| {episode:02d} | {len(lines)} | {alignment_report.status} | "
            f"{alignment_report.readable_ocr_count}/{alignment_report.sampled_count} | "
            f"{alignment_report.avg_similarity:.2f} | {action} | `{source_path.name}` | "
            f"`{output_srt.relative_to(subtitle_dir)}` |"
        )
        count += 1
        if pause_check:
            pause_check()
    rows.append("")
    problem_reports = [report for report in reports if report.status != "pass"]
    if problem_reports:
        rows.append("## 需要留意")
        for report in problem_reports:
            rows.append(f"- ep{report.episode:02d}: {report.status} - " + "; ".join(report.notes))
        rows.append("")
    if count == 0:
        rows.append("未发现可解析的上传 SRT，对应视频将进入自动字幕生成。")
    elif regenerated:
        rows.append(f"严重低匹配且已开启 `regenerate_on_misalign` 的集数已重生成字幕：{regenerated} 集。")
    else:
        rows.append("上传 SRT 已转换为后续检测使用的 episode subtitle JSON；严重低匹配默认只告警，不自动重跑。")
    (subtitle_dir / "summary_report.md").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return UploadedSubtitleLoadResult(count=count, alignment_reports=reports, regenerated=regenerated)


def _write_generated_subtitle_summary(
    output_dir: Path,
    results: list[SubtitlePipelineResult],
    *,
    skipped_episodes: list[int] | None = None,
    uploaded_episodes: set[int] | None = None,
) -> None:
    lines = [
        "# Chapter 2 Subtitle Generation Summary",
        "",
        "| Episode | Status | Lines | OCR coverage | Similarity | ASR engine | SRT |",
        "|---:|---|---:|---:|---:|---|---|",
    ]
    skipped_episodes = sorted(set(skipped_episodes or []))
    uploaded_episodes = set(uploaded_episodes or set())
    for episode in skipped_episodes:
        existing_label = "uploaded" if episode in uploaded_episodes else "existing"
        quality = _existing_subtitle_quality(output_dir, episode)
        if quality:
            lines.append(
                f"| {episode:02d} | {quality.get('status', 'existing')} | "
                f"{quality.get('line_count', 0)} | {quality.get('ocr_text_count', 0)}/"
                f"{quality.get('sampled_ocr_count', 0)} | "
                f"{float(quality.get('avg_asr_ocr_similarity', 0) or 0):.2f} | {existing_label} | "
                f"`ep{episode:02d}/ep{episode:02d}.srt` |"
            )
        else:
            lines.append(
                f"| {episode:02d} | {existing_label} | 0 | 0/0 | 0.00 | {existing_label} | "
                f"`ep{episode:02d}/ep{episode:02d}.srt` |"
            )
    for result in results:
        quality = result.quality
        rel_srt = result.final_srt_path.relative_to(output_dir)
        lines.append(
            f"| {result.episode:02d} | {quality.status} | {quality.line_count} | "
            f"{quality.ocr_text_count}/{quality.sampled_ocr_count} | "
            f"{quality.avg_asr_ocr_similarity:.2f} | {result.asr_engine_used} | `{rel_srt}` |"
        )
    review = [result for result in results if result.quality.status != "pass"]
    lines.append("")
    if review:
        lines.append("## Needs Review")
        for result in review:
            lines.append(f"- ep{result.episode:02d}: " + "; ".join(result.quality.notes))
    else:
        lines.append("All processed episodes passed the configured automatic subtitle checks.")
    (output_dir / "summary_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _episode_subtitle_complete(subtitle_dir: Path, episode: int) -> bool:
    ep_name = f"ep{episode:02d}"
    episode_dir = subtitle_dir / ep_name
    srt_path = episode_dir / f"{ep_name}.srt"
    json_path = episode_dir / f"{ep_name}.json"
    try:
        lines = parse_srt(srt_path)
        payload = EpisodeSubtitle(**json.loads(json_path.read_text(encoding="utf-8")))
    except (OSError, ValueError, UnicodeError, json.JSONDecodeError):
        return False
    return (bool(lines) and payload.episode == episode and not payload.subtitle_missing
            and [(line.start_ms, line.end_ms, line.text.strip()) for line in lines]
            == [(line.start_ms, line.end_ms, line.text.strip()) for line in payload.lines])


def _existing_subtitle_quality(subtitle_dir: Path, episode: int) -> dict | None:
    ep_name = f"ep{episode:02d}"
    quality_path = subtitle_dir / ep_name / f"{ep_name}_quality.json"
    if not quality_path.exists():
        return None
    try:
        data = json.loads(quality_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _existing_subtitle_review_count(subtitle_dir: Path) -> int:
    count = 0
    for quality_path in subtitle_dir.glob("ep*/ep*_quality.json"):
        try:
            data = json.loads(quality_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and str(data.get("status", "")) != "pass":
            count += 1
    return count


def _update_subtitle_progress(
    *,
    state_path: Path,
    project_id: str,
    project_dir: Path,
    task_id: str | None,
    completed: int,
    total: int,
    message: str,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    progress = int(round((completed / max(1, total)) * 100))
    mark_stage_progress(
        state_path,
        drama_id=project_id,
        stage="subtitle",
        progress=progress,
        message=message,
    )
    _update_running_task_record(project_dir, task_id, message=message)
    if progress_callback:
        progress_callback(progress)


def _update_preprocess_progress(
    *,
    state_path: Path,
    project_id: str,
    project_dir: Path,
    task_id: str | None,
    completed: int,
    total: int,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    progress = int(round((completed / max(1, total)) * 100))
    message = f"预处理：{completed}/{total}"
    mark_stage_progress(
        state_path,
        drama_id=project_id,
        stage="preprocess",
        progress=progress,
        message=message,
    )
    _update_running_task_record(project_dir, task_id, message=message)
    if progress_callback:
        progress_callback(progress)


def _update_running_task_record(project_dir: Path, task_id: str | None, *, message: str) -> None:
    if not task_id:
        return
    history_path = project_dir / "task_history.json"
    if not history_path.exists():
        return
    try:
        history = json.loads(history_path.read_text(encoding="utf-8"))
    except Exception:
        return
    items = history.get("items", []) if isinstance(history, dict) else []
    if not isinstance(items, list):
        return
    updated = False
    now = datetime.now(timezone.utc).isoformat()
    for item in items:
        if isinstance(item, dict) and str(item.get("task_id", "")) == str(task_id):
            item["message"] = message
            item["updated_at"] = now
            updated = True
            break
    if updated:
        atomic_write_json(history_path, history)


def _refresh_input_error(*, normalized_dir: Path, video_meta_path: Path, subtitle_dir: Path) -> str | None:
    if not normalized_dir.exists() or not video_meta_path.exists():
        return "Preprocessed videos not found; run preprocess or full pipeline first"
    if not subtitle_dir.exists():
        return "Episode subtitles not found; run full pipeline or upload SRT files first"
    if not any(subtitle_dir.glob("ep*/*.json")):
        return "No episode subtitle JSON files found; run full pipeline first"
    return None


def _raise_if_paused(control_path: Path | None, task_id: str | None) -> None:
    if control_path is None or not task_id or not control_path.exists():
        return
    try:
        control = json.loads(control_path.read_text(encoding="utf-8"))
    except Exception:
        return
    if (
        isinstance(control, dict)
        and str(control.get("action", "")) == "pause"
        and str(control.get("task_id", "")) == str(task_id)
    ):
        raise TaskPaused("Paused by user")


def _write_json(path: Path, data: object) -> None:
    atomic_write_json(path, data)
