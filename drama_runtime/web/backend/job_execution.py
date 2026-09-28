"""Adapters preserve existing business functions; the queue owns orchestration."""
from __future__ import annotations

import errno
import json
import os
import urllib.error
from pathlib import Path

from slicer.atomic_io import atomic_write_json
from slicer.episode_discovery import collect_episode_videos
from web.backend import batch_import, services, tasks, subtitle_studio
from web.backend.storage_paths import drama_config_path
from web.backend.pipeline_progress import FullPipelineProgressReporter


class RetryableError(RuntimeError):
    pass


def is_retryable(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in {408, 429, 500, 502, 503, 504}
    if isinstance(exc, urllib.error.URLError):
        return is_retryable(exc.reason) if isinstance(exc.reason, Exception) else False
    if isinstance(exc, (PermissionError, FileNotFoundError, ValueError)):
        return False
    if isinstance(exc, (RetryableError, TimeoutError, ConnectionError)):
        return True
    return isinstance(exc, OSError) and exc.errno in {
        errno.EAGAIN, errno.EBUSY, errno.EINTR, errno.ETIMEDOUT,
        errno.ECONNRESET, errno.ENETDOWN, errno.ENETUNREACH, errno.ESTALE,
    }


def ensure_batch_project(item, store, outputs_root, input_root):
    p = item["payload"]
    if item["job_type"] != "batch_import":
        return
    job = store.get(item["job_id"])
    if p.get("adopt_legacy"):
        metadata = outputs_root / item["project_id"] / "project_meta.json"
        if not metadata.exists() or str(json.loads(metadata.read_text()).get("drama_id")) != str(p["drama_id"]):
            raise ValueError("Legacy project identity cannot be verified")
        return
    services.create_project(
        name=p["project_name"], drama_id=p["drama_id"], drama_name=p.get("drama_name"),
        asset_code=p.get("asset_code"), created_by=job["created_by"],
        outputs_root=outputs_root, input_root=input_root,
        reserved_project_id=item["project_id"], reservation_id=item["id"],
    )


def validate_subtitles(project_id, input_root, outputs_root):
    videos = collect_episode_videos(input_folder=input_root / project_id, include_trimmed=False)
    episodes = [ep for ep, _ in videos] or [ep for ep, _ in tasks._collect_uploaded_srts(input_root / project_id)]
    missing = batch_import._missing_generated_subtitles(outputs_root / project_id / "episode_subtitles", episodes)
    if not episodes or missing:
        raise tasks.ProcessRequestError(f"Final subtitle validation failed: {missing or 'no videos'}")
    return {"validation_status": "passed", "video_count": len(videos), "subtitle_count": len(episodes)}


def execute(item, store, outputs_root, input_root):
    p = item["payload"]
    stage = p.get("stage", item["job_type"])
    project_id = item["project_id"]
    kwargs = dict(p.get("options", {}))
    kwargs.update(project_id=project_id, outputs_root=outputs_root)
    if item["attempt"] > 1:
        kwargs["force"] = False
    owner = _progress_owner(stage)
    if stage == "full":
        reporter = FullPipelineProgressReporter(store, item)
        reporter.report("preprocess", 0, "preprocess 0%")
        kwargs["progress_callback"] = reporter.report
    else:
        store.update_business_progress(
            item,
            owner=owner,
            stage=stage,
            stage_progress=0,
            overall_progress=1,
        )
    if stage == "batch_import":
        return execute_batch_item(item, store, outputs_root, input_root)
    handlers = {"preprocess": tasks.run_preprocess_job, "subtitle": tasks.run_subtitle_job,
                "full": tasks.run_full_pipeline_job, "refresh_clips": tasks.run_refresh_clips_job}
    if stage in handlers:
        kwargs.update(task_id=item["id"], input_root=input_root, config_path=drama_config_path("settings.yaml"))
        handlers[stage](**kwargs)
        if stage in {"subtitle", "full", "refresh_clips"}:
            return validate_subtitles(project_id, input_root, outputs_root)
        return {"validation_status": "stage_completed"}
    handlers = {"subtitle_asr": subtitle_studio.run_asr_job,
                "subtitle_correct": subtitle_studio.run_correction_job,
                "subtitle_preview": subtitle_studio.run_preview_job,
                "subtitle_burn": subtitle_studio.run_burn_job}
    if stage not in handlers:
        raise ValueError(f"Unknown job type: {stage}")
    if stage != "subtitle_correct":
        kwargs["input_root"] = input_root
    if stage != "subtitle_asr":
        kwargs.pop("force", None)
    handlers[stage](**kwargs)
    return {"validation_status": "stage_completed"}


def execute_batch_item(item, store, outputs_root, input_root):
    p = item["payload"]
    source_dir = Path(p["source_dir"])
    # A vanished SMB mount differs from a missing file on a mounted share.
    if str(source_dir).startswith("/Volumes/") and len(source_dir.parts) > 2 and not Path(*source_dir.parts[:3]).exists():
        raise RetryableError("Source volume is not mounted")
    videos = batch_import.discover_episode_videos(source_dir)
    snapshot = [{"episode": ep, "name": path.name, "size": path.stat().st_size,
                 "mtime_ns": path.stat().st_mtime_ns} for ep, path in videos]
    checkpoint = outputs_root / item["project_id"] / "source_manifest.json"
    if checkpoint.exists():
        if json.loads(checkpoint.read_text()) != snapshot:
            raise ValueError("Source videos changed since this job started; review before retry")
    else:
        expected = p.get("episode_count") or p.get("video_count")
        if expected and len(videos) != int(expected):
            raise ValueError(f"Source episode count changed: expected {expected}, found {len(videos)}")
        atomic_write_json(checkpoint, snapshot)
    project_id = item["project_id"]
    destination = input_root / project_id
    def update(stage, stage_progress, overall_progress):
        store.update_business_progress(
            item,
            owner="batch_import",
            stage=stage,
            stage_progress=stage_progress,
            overall_progress=overall_progress,
        )

    update("copy_missing", 0, 10)
    missing = batch_import._video_files_needing_copy(videos, destination)
    batch_import._copy_episode_videos(missing, destination,
        progress=lambda done: update(
            "copy_missing",
            round(100 * done / max(len(missing), 1)),
            10 + round(30 * done / max(len(missing), 1)),
        ))
    subtitles, _ = batch_import._discover_valid_subtitle_files(Path(p["resource_dir"]), [ep for ep, _ in videos])
    batch_import._copy_subtitles(batch_import._subtitle_files_needing_copy(subtitles, destination), destination)
    update("subtitle", 0, 45)
    tasks.run_subtitle_job(
        project_id=project_id,
        input_root=input_root,
        outputs_root=outputs_root,
        task_id=item["id"],
        config_path=drama_config_path("settings.yaml"),
        progress_callback=lambda progress: update(
            "subtitle", progress, 45 + round(45 * progress / 100)
        ),
    )
    update("validate", 0, 95)
    result = batch_import._reconcile_batch_item(item=p, result={"project_id": project_id},
        outputs_root=outputs_root, input_root=input_root, task_id=item["id"])
    result.update(validate_subtitles(project_id, input_root, outputs_root))
    actual = collect_episode_videos(input_folder=destination, include_trimmed=False)
    if {ep for ep, _ in actual} != {ep for ep, _ in videos}:
        raise ValueError("Target video episode set differs from source")
    final_snapshot = [{"episode": ep, "name": path.name, "size": path.stat().st_size,
                       "mtime_ns": path.stat().st_mtime_ns} for ep, path in batch_import.discover_episode_videos(source_dir)]
    if final_snapshot != snapshot:
        raise ValueError("Source changed during import; final validation rejected")
    return result


def _progress_owner(stage: str) -> str:
    if stage == "batch_import":
        return "batch_import"
    if stage.startswith("subtitle"):
        return "subtitle_pipeline"
    if stage in {"full", "refresh_clips"}:
        return "full_pipeline"
    if stage == "preprocess":
        return "preprocess_pipeline"
    return f"{stage}_pipeline"
