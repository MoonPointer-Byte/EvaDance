from __future__ import annotations

import csv
import json
import os
import re
import shutil
import threading
import uuid
import zipfile
from collections import Counter
from contextlib import contextmanager
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any

import yaml

from slicer.atomic_io import atomic_write_json
from slicer.execution_guard import acquire_guard
from slicer.environment import CheckResult, check_ffmpeg, check_python_packages
from slicer.episode_discovery import episode_from_name, is_sidecar_file
from slicer.detection_utils import load_episode_subtitles
from slicer.models import ClipRecipe, ClipSegment, VideoMeta
from slicer.process_control import run_ffmpeg
from slicer.render import load_render_settings, render_recipe
from slicer.state import PipelineState, mark_stage_running, save_state, utc_now
from slicer.subtitle_gen.settings import load_settings as load_subtitle_settings
from web.backend.rule_repository import RuleConfigurationError, RuleRepository, resolve_rule_repository
from web.backend.storage_paths import drama_config_path, drama_runtime_log_path


class ProjectNotFoundError(FileNotFoundError):
    pass


class ClipNotFoundError(FileNotFoundError):
    pass


class ProjectExistsError(FileExistsError):
    pass


class ExportNotFoundError(FileNotFoundError):
    pass


class ProjectTaskLockedError(RuntimeError):
    def __init__(self, project_id: str, lock: dict[str, Any] | None = None) -> None:
        super().__init__(project_id)
        self.project_id = project_id
        self.lock = lock or {}


VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
SRT_EXTENSIONS = {".srt"}
ZIP_EXTENSIONS = {".zip"}
REVIEW_STATUSES = {"auto_pass", "needs_review", "approved", "rejected"}
PROCESS_STAGES = {
    "preprocess", "subtitle", "full", "refresh_clips",
    "subtitle_asr", "subtitle_correct", "subtitle_preview", "subtitle_burn", "batch_import",
}
TASK_FINAL_STATUSES = {"completed", "failed", "paused"}
HOOK_PATTERN_ORDER = ["emotion", "supernatural", "identity", "visual", "suspense"]
BREAKPOINT_PATTERN_ORDER = ["suspense_reveal", "sudden_action", "identity_expose", "relation_shift"]
RULE_KINDS = {"hook", "breakpoint"}
DIAGNOSTIC_TEXT_EXTENSIONS = {".csv", ".json", ".log", ".md", ".txt", ".yaml", ".yml"}
DIAGNOSTIC_EXCLUDED_DIRS = {"clips", "exports", "previews", "samples", "work"}
DIAGNOSTIC_MAX_FILE_BYTES = 5 * 1024 * 1024


def _project_task_limit() -> int:
    try:
        return max(1, int(os.getenv("MAX_CONCURRENT_PROJECT_TASKS", "2")))
    except ValueError:
        return 2


_PROJECT_TASK_SLOTS = threading.BoundedSemaphore(_project_task_limit())
_TASK_GUARDS: dict[str, int] = {}


@contextmanager
def project_task_slot():
    """Share the heavy-project concurrency limit across API and batch jobs."""
    with _PROJECT_TASK_SLOTS:
        yield


DEFAULT_RENDER_PRESETS: dict[str, dict[str, Any]] = {
    "tiktok_720p": {
        "label": "TikTok/Reels 720p",
        "target_width": 720,
        "target_height": 1280,
        "fit_mode": "contain",
        "target_fps": 30,
        "video_codec": "libx264",
        "crf": 20,
        "video_bitrate": None,
        "maxrate": None,
        "bufsize": None,
        "preset": "medium",
        "audio_codec": "aac",
        "audio_bitrate": "160k",
    },
    "vertical_1080p": {
        "label": "竖屏高清 1080p",
        "target_width": 1080,
        "target_height": 1920,
        "fit_mode": "contain",
        "target_fps": 30,
        "video_codec": "libx264",
        "crf": 21,
        "video_bitrate": None,
        "maxrate": None,
        "bufsize": None,
        "preset": "medium",
        "audio_codec": "aac",
        "audio_bitrate": "192k",
    },
    "shorts_1080p": {
        "label": "YouTube Shorts 1080p",
        "target_width": 1080,
        "target_height": 1920,
        "fit_mode": "contain",
        "target_fps": 30,
        "video_codec": "libx264",
        "crf": 20,
        "video_bitrate": None,
        "maxrate": None,
        "bufsize": None,
        "preset": "medium",
        "audio_codec": "aac",
        "audio_bitrate": "192k",
    },
    "review_540p": {
        "label": "快速审核 540p",
        "target_width": 540,
        "target_height": 960,
        "fit_mode": "contain",
        "target_fps": 30,
        "video_codec": "libx264",
        "crf": 24,
        "video_bitrate": None,
        "maxrate": None,
        "bufsize": None,
        "preset": "veryfast",
        "audio_codec": "aac",
        "audio_bitrate": "128k",
    },
}


def apply_runtime_settings(local_settings_path: Path | None = None) -> None:
    local_settings_path = local_settings_path or drama_config_path("local_settings.json")
    local = _load_local_settings(local_settings_path)
    llm = local.get("llm", {})
    if not isinstance(llm, dict):
        return
    mappings = {
        "api_key": "LLM_API_KEY",
        "base_url": "LLM_BASE_URL",
        "model": "LLM_MODEL",
    }
    for field, env_name in mappings.items():
        value = str(llm.get(field, "") or "").strip()
        if value:
            os.environ[env_name] = value


def get_app_settings(
    *,
    config_path: Path | None = None,
    local_settings_path: Path | None = None,
) -> dict[str, Any]:
    config_path = config_path or drama_config_path("settings.yaml")
    local_settings_path = local_settings_path or drama_config_path("local_settings.json")
    apply_runtime_settings(local_settings_path)
    subtitle_settings = load_subtitle_settings(config_path)
    checks = check_ffmpeg(subtitle_settings.ffmpeg_path, subtitle_settings.ffprobe_path) + check_python_packages()
    ok_count = sum(1 for item in checks if item.ok)
    return {
        "llm": _llm_status(local_settings_path),
        "render": get_render_settings(config_path=config_path),
        "environment": {
            "checks": [_check_payload(item) for item in checks],
            "summary": {
                "ok": ok_count,
                "total": len(checks),
                "status": "pass" if ok_count == len(checks) else "needs_attention",
            },
        },
    }


def update_llm_settings(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    clear_api_key: bool = False,
    local_settings_path: Path | None = None,
) -> dict[str, Any]:
    local_settings_path = local_settings_path or drama_config_path("local_settings.json")
    local = _load_local_settings(local_settings_path)
    llm = local.get("llm", {})
    if not isinstance(llm, dict):
        llm = {}

    if clear_api_key:
        llm.pop("api_key", None)
        os.environ.pop("LLM_API_KEY", None)
    elif api_key is not None:
        cleaned_key = api_key.strip()
        if cleaned_key:
            llm["api_key"] = cleaned_key

    if base_url is not None:
        cleaned_base_url = base_url.strip().rstrip("/")
        if cleaned_base_url and not cleaned_base_url.startswith(("http://", "https://")):
            raise ValueError("LLM base URL must start with http:// or https://")
        if cleaned_base_url:
            llm["base_url"] = cleaned_base_url

    if model is not None:
        cleaned_model = model.strip()
        if not cleaned_model:
            raise ValueError("LLM model cannot be empty")
        llm["model"] = cleaned_model

    local["llm"] = llm
    _write_json(local_settings_path, local)
    apply_runtime_settings(local_settings_path)
    return _llm_status(local_settings_path)


def get_render_settings(
    *,
    config_path: Path | None = None,
) -> dict[str, Any]:
    config_path = config_path or drama_config_path("settings.yaml")
    data = _read_yaml_dict(config_path)
    presets = _render_presets_from_config(data)
    selected = str(presets.get("selected") or "tiktok_720p")
    profiles = presets["profiles"]
    if selected not in profiles:
        selected = "tiktok_720p" if "tiktok_720p" in profiles else next(iter(profiles), "custom")
    effective = load_render_settings(config_path).model_dump()
    return {
        "selected": selected,
        "profiles": profiles,
        "effective": effective,
    }


def update_render_preset(
    *,
    selected: str,
    config_path: Path | None = None,
) -> dict[str, Any]:
    config_path = config_path or drama_config_path("settings.yaml")
    cleaned = selected.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", cleaned):
        raise ValueError("Invalid render preset")
    data = _read_yaml_dict(config_path)
    presets = _render_presets_from_config(data)
    if cleaned not in presets["profiles"]:
        raise ValueError("Unknown render preset")
    data["render_presets"] = {
        "selected": cleaned,
        "profiles": presets["profiles"],
    }
    render = data.setdefault("render", {})
    if isinstance(render, dict):
        render["output_preset"] = cleaned
    _write_yaml(config_path, data)
    return get_render_settings(config_path=config_path)


def list_projects(outputs_root: Path = Path("outputs")) -> list[dict[str, Any]]:
    if not outputs_root.exists():
        return []
    projects: list[dict[str, Any]] = []
    for project_dir in sorted(path for path in outputs_root.iterdir() if path.is_dir()):
        summary = _project_summary(project_dir)
        if summary is not None:
            projects.append(summary)
    projects.sort(key=lambda item: str(item.get("created_at") or item.get("updated_at") or ""), reverse=True)
    return projects


def create_project(
    *,
    name: str | None,
    drama_id: str | None = None,
    drama_name: str | None = None,
    asset_code: str | None = None,
    display_name_separator: str = "-",
    created_by: str | None = None,
    outputs_root: Path = Path("outputs"),
    input_root: Path = Path("data/input"),
    reserved_project_id: str | None = None,
    reservation_id: str | None = None,
) -> dict[str, Any]:
    clean_drama_id = str(drama_id or "").strip()
    clean_drama_name = str(drama_name or name or "").strip()
    clean_asset_code = str(asset_code or "").strip()
    if clean_drama_id and clean_drama_name and clean_asset_code:
        separator = "_" if display_name_separator == "_" else "-"
        display_name = separator.join((clean_drama_id, clean_drama_name, clean_asset_code))
        project_id_seed = display_name
    else:
        display_name = str(name or clean_drama_name or "drama").strip() or "drama"
        project_id_seed = display_name
    project_id = _slugify(project_id_seed)
    project_id = reserved_project_id or _unique_project_id(project_id, outputs_root=outputs_root, input_root=input_root)
    if Path(project_id).name != project_id or project_id in {".", ".."}:
        raise ValueError("Invalid project ID")
    project_dir = outputs_root / project_id
    input_dir = input_root / project_id
    if reserved_project_id:
        marker = project_dir / ".job_reservation.json"
        if marker.exists() and _read_json(marker).get("id") != reservation_id:
            raise ProjectExistsError(project_id)
        if (project_dir / "project_meta.json").exists() and not marker.exists():
            raise ProjectExistsError(project_id)
        project_dir.mkdir(parents=True, exist_ok=True)
        _write_json(marker, {"id": reservation_id})
        input_dir.mkdir(parents=True, exist_ok=True)
        if (project_dir / "project_meta.json").exists() and (project_dir / "state.json").exists():
            return {**_read_json(project_dir / "project_meta.json"), "input_dir": str(input_dir), "output_dir": str(project_dir)}
    else:
        project_dir.mkdir(parents=True, exist_ok=False)
        input_dir.mkdir(parents=True, exist_ok=False)
    now = utc_now()
    creator = (created_by or os.getenv("USER") or os.getenv("USERNAME") or "本地用户").strip() or "本地用户"
    metadata = {
        "id": project_id,
        "name": display_name,
        "display_name": display_name,
        "drama_id": clean_drama_id,
        "drama_name": clean_drama_name,
        "asset_code": clean_asset_code,
        "created_by": creator,
        "created_at": now,
    }
    save_state(
        project_dir / "state.json",
        PipelineState(
            drama_id=project_id,
            status="pending",
            current_stage=None,
            progress=0,
            message="Project created",
            created_at=now,
            updated_at=now,
        ),
    )
    _write_json(project_dir / "project_meta.json", metadata)
    return {
        "id": project_id,
        "name": display_name,
        "display_name": display_name,
        "drama_id": clean_drama_id,
        "drama_name": clean_drama_name,
        "asset_code": clean_asset_code,
        "created_by": creator,
        "created_at": now,
        "input_dir": str(input_dir),
        "output_dir": str(project_dir),
    }


def delete_project(
    project_id: str,
    *,
    outputs_root: Path = Path("outputs"),
    input_root: Path = Path("data/input"),
) -> dict[str, Any]:
    project_dir = _project_dir(project_id, outputs_root)
    lock_path = project_dir / "task.lock"
    if lock_path.exists():
        raise ProjectTaskLockedError(project_id, _read_lock(lock_path))
    input_dir = input_root / project_id
    shutil.rmtree(project_dir)
    if input_dir.exists():
        shutil.rmtree(input_dir)
    return {
        "id": project_id,
        "output_dir": str(project_dir),
        "input_dir": str(input_dir),
        "deleted": True,
    }


def get_project_status(project_id: str, outputs_root: Path = Path("outputs")) -> dict[str, Any]:
    project_dir = _project_dir(project_id, outputs_root)
    metadata = _project_metadata(project_dir)
    state_path = project_dir / "state.json"
    if state_path.exists():
        state = _read_json(state_path)
        return {
            **metadata,
            **state,
            "id": project_id,
            "name": metadata.get("name") or metadata.get("display_name") or project_id,
        }
    summary = _project_summary(project_dir)
    if summary is None:
        raise ProjectNotFoundError(project_id)
    return {
        **metadata,
        "drama_id": project_id,
        "status": summary["status"],
        "current_stage": summary["current_stage"],
        "progress": summary["progress"],
        "message": summary["message"],
        "stages": {},
    }


def get_project_pairing(
    project_id: str,
    input_root: Path = Path("data/input"),
    outputs_root: Path = Path("outputs"),
) -> dict[str, Any]:
    input_dir = _input_project_dir(project_id, input_root)
    videos: dict[int, Path] = {}
    srts: dict[int, Path] = {}
    try:
        project_dir = _project_dir(project_id, outputs_root)
        generated_srts = _collect_generated_srts(project_dir)
    except ProjectNotFoundError:
        generated_srts = {}
    video_zip_files: list[str] = []
    srt_zip_files: list[str] = []
    unpaired_files: list[str] = []
    for path in sorted(item for item in input_dir.iterdir() if item.is_file() and not is_sidecar_file(item)):
        episode = episode_from_name(path.name)
        suffix = path.suffix.lower()
        if suffix in ZIP_EXTENSIONS:
            has_video, has_srt = _zip_content_kinds(path)
            if has_video or not has_srt:
                video_zip_files.append(path.name)
            if has_srt:
                srt_zip_files.append(path.name)
            continue
        if episode is None:
            unpaired_files.append(path.name)
            continue
        if suffix in VIDEO_EXTENSIONS:
            videos[episode] = path
        elif suffix in SRT_EXTENSIONS:
            srts[episode] = path
        else:
            unpaired_files.append(path.name)
    episodes = sorted(set(videos) | set(srts) | set(generated_srts))
    video_count = len(videos)
    srt_count = len(srts)
    generated_srt_count = len(generated_srts)
    subtitle_status = "待生成字幕"
    if srt_count or srt_zip_files:
        subtitle_status = "字幕已上传"
    elif generated_srt_count:
        subtitle_status = "字幕已生成"
    return {
        "project_id": project_id,
        "input_dir": str(input_dir),
        "summary": {
            "video_count": video_count,
            "srt_count": srt_count,
            "generated_srt_count": generated_srt_count,
            "video_zip_files": video_zip_files,
            "srt_zip_files": srt_zip_files,
            "episode_upload_status": "剧集已上传" if video_count or video_zip_files else "待上传剧集",
            "subtitle_upload_status": subtitle_status,
        },
        "episodes": [
            {
                "episode": episode,
                "video": videos.get(episode).name if episode in videos else None,
                "srt": (srts.get(episode) or generated_srts.get(episode)).name if episode in srts or episode in generated_srts else None,
                "srt_source": "uploaded" if episode in srts else ("generated" if episode in generated_srts else None),
                "uploaded_srt": srts.get(episode).name if episode in srts else None,
                "generated_srt": generated_srts.get(episode).name if episode in generated_srts else None,
                "generated_srt_download_url": f"/api/projects/{project_id}/subtitles/{episode}/download" if episode in generated_srts else None,
                "video_present": episode in videos,
                "srt_present": episode in srts or episode in generated_srts,
                "uploaded_srt_present": episode in srts,
                "generated_srt_present": episode in generated_srts,
            }
            for episode in episodes
        ],
        "unpaired_files": unpaired_files,
    }


def resolve_episode_subtitle_path(
    project_id: str,
    episode: int,
    outputs_root: Path = Path("outputs"),
) -> Path:
    project_dir = _project_dir(project_id, outputs_root)
    srts = _collect_generated_srts(project_dir)
    path = srts.get(int(episode))
    if path is None or not path.exists():
        raise FileNotFoundError(f"Subtitle not found for episode {episode}")
    return path


def save_uploaded_file(
    *,
    project_id: str,
    filename: str,
    fileobj,
    input_root: Path = Path("data/input"),
) -> dict[str, Any]:
    input_dir = _input_project_dir(project_id, input_root)
    safe_name = _safe_filename(filename)
    output_path = input_dir / safe_name
    with output_path.open("wb") as out:
        while True:
            chunk = fileobj.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    result = {
        "filename": safe_name,
        "path": str(output_path),
        "size": output_path.stat().st_size,
    }
    if output_path.suffix.lower() in ZIP_EXTENSIONS:
        extracted, skipped = _extract_uploaded_zip(output_path, input_dir)
        result["extracted"] = extracted
        result["extracted_count"] = len(extracted)
        result["skipped_count"] = skipped
    return result


def _extract_uploaded_zip(zip_path: Path, input_dir: Path) -> tuple[list[dict[str, Any]], int]:
    allowed_extensions = VIDEO_EXTENSIONS | SRT_EXTENSIONS
    extracted: list[dict[str, Any]] = []
    skipped = 0
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid zip file") from exc

    with archive:
        for info in archive.infolist():
            raw_name = info.filename.replace("\\", "/")
            parts = [part for part in raw_name.split("/") if part]
            basename = parts[-1] if parts else ""
            if info.is_dir() or not basename or basename.startswith(".") or "__MACOSX" in parts:
                skipped += 1
                continue
            suffix = Path(basename).suffix.lower()
            if suffix not in allowed_extensions:
                skipped += 1
                continue
            safe_name = _safe_filename(basename)
            target_path = input_dir / safe_name
            with archive.open(info, "r") as source, target_path.open("wb") as target:
                shutil.copyfileobj(source, target)
            extracted.append(
                {
                    "filename": safe_name,
                    "path": str(target_path),
                    "size": target_path.stat().st_size,
                    "source_zip": zip_path.name,
                }
            )
    return extracted, skipped


def _zip_content_kinds(zip_path: Path) -> tuple[bool, bool]:
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        return True, False
    has_video = False
    has_srt = False
    with archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            suffix = Path(info.filename.replace("\\", "/")).suffix.lower()
            has_video = has_video or suffix in VIDEO_EXTENSIONS
            has_srt = has_srt or suffix in SRT_EXTENSIONS
    return has_video, has_srt


def list_project_clips(project_id: str, outputs_root: Path = Path("outputs")) -> list[dict[str, Any]]:
    project_dir = _project_dir(project_id, outputs_root)
    manifest_path = _first_existing(project_dir / "render_manifest.json", project_dir / "render" / "render_manifest.json")
    if not manifest_path.exists():
        return []
    records = _read_json(manifest_path)
    if not isinstance(records, list):
        return []
    return [_clip_summary(project_id, record) for record in records if isinstance(record, dict)]


def get_project_clip(project_id: str, clip_id: str, outputs_root: Path = Path("outputs")) -> dict[str, Any]:
    for clip in list_project_clips(project_id, outputs_root):
        if clip["id"] == clip_id or clip["recipe_id"] == clip_id:
            return clip
    raise ClipNotFoundError(clip_id)


def resolve_clip_path(project_id: str, clip_id: str, outputs_root: Path = Path("outputs")) -> Path:
    clip = get_project_clip(project_id, clip_id, outputs_root)
    path = Path(clip["output_path"])
    if not path.is_absolute():
        path = Path.cwd() / path
    if not path.exists():
        raise ClipNotFoundError(clip_id)
    return path


def resolve_clip_preview_path(
    project_id: str,
    clip_id: str,
    outputs_root: Path = Path("outputs"),
    config_path: Path | None = None,
) -> Path:
    config_path = config_path or drama_config_path("settings.yaml")
    project_dir = _project_dir(project_id, outputs_root)
    clip = get_project_clip(project_id, clip_id, outputs_root)
    source_path = resolve_clip_path(project_id, clip_id, outputs_root)
    preview_dir = project_dir / "previews"
    preview_path = preview_dir / f"{_safe_artifact_id(str(clip['id']))}_360p.mp4"
    if preview_path.exists() and preview_path.stat().st_mtime >= source_path.stat().st_mtime:
        return preview_path

    preview_dir.mkdir(parents=True, exist_ok=True)
    settings = load_render_settings(config_path)
    command = _preview_command(
        ffmpeg_path=settings.ffmpeg_path,
        source_path=source_path,
        output_path=preview_path,
    )
    _run_preview_command(
        command,
        timeout_sec=settings.preview_ffmpeg_execution_timeout_sec,
        termination_grace_sec=settings.media_termination_grace_sec,
        source_path=source_path,
        output_path=preview_path,
    )
    if not preview_path.exists():
        raise ClipNotFoundError(clip_id)
    return preview_path


def acquire_project_task_lock(
    *,
    project_id: str,
    stage: str,
    retry: bool = False,
    outputs_root: Path = Path("outputs"),
    task_id: str | None = None,
) -> dict[str, Any]:
    if stage not in PROCESS_STAGES:
        raise ValueError(f"Invalid process stage: {stage}")
    project_dir = _project_dir(project_id, outputs_root)
    try:
        guard_fd = acquire_guard(project_dir / ".task.guard")
    except BlockingIOError:
        raise ProjectTaskLockedError(project_id, _read_lock(project_dir / "task.lock")) from None
    lock_path = project_dir / "task.lock"
    if lock_path.exists():
        current = _read_lock(lock_path)
        if retry and _project_failed(project_dir):
            lock_path.unlink(missing_ok=True)
        else:
            os.close(guard_fd)
            raise ProjectTaskLockedError(project_id, current)

    lock = {
        "project_id": project_id,
        "stage": stage,
        "task_id": task_id or uuid.uuid4().hex,
        "pid": os.getpid(),
        "created_at": utc_now(),
    }
    try:
        fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    except FileExistsError:
        os.close(guard_fd)
        raise ProjectTaskLockedError(project_id, _read_lock(lock_path)) from None

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(lock, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        queued_stage = {
            "refresh_clips": "detect",
            "subtitle": "subtitle",
            "subtitle_asr": "subtitle",
            "subtitle_correct": "subtitle",
            "subtitle_preview": "subtitle",
            "subtitle_burn": "subtitle",
        }.get(stage, "preprocess")
        message = {
            "preprocess": "Queued preprocess",
            "subtitle": "Queued subtitle generation",
            "full": "Queued full pipeline",
            "refresh_clips": "Queued clip refresh",
            "subtitle_asr": "Queued subtitle ASR",
            "subtitle_correct": "Queued subtitle correction",
            "subtitle_preview": "Queued subtitle preview",
            "subtitle_burn": "Queued subtitle burn-in",
            "batch_import": "Queued batch import",
        }[stage]
        if not stage.startswith("subtitle_") and stage != "batch_import":
            mark_stage_running(project_dir / "state.json", drama_id=project_id, stage=queued_stage, message=message)
        _record_task_started(project_dir, lock, message=message)
    except Exception:
        lock_path.unlink(missing_ok=True)
        os.close(guard_fd)
        raise
    _TASK_GUARDS[lock["task_id"]] = guard_fd
    return lock


def get_project_tasks(project_id: str, outputs_root: Path = Path("outputs")) -> dict[str, Any]:
    project_dir = _project_dir(project_id, outputs_root)
    lock_path = project_dir / "task.lock"
    history = _load_task_history(project_dir)
    items = [item for item in history.get("items", []) if isinstance(item, dict)]
    items.sort(key=lambda item: str(item.get("created_at", "")), reverse=True)
    current = _read_lock(lock_path) if lock_path.exists() else None
    if current:
        task_id = str(current.get("task_id", ""))
        history_item = next((item for item in items if str(item.get("task_id", "")) == task_id), None)
        if history_item:
            current["status"] = str(history_item.get("status", "running") or "running")
            current["message"] = str(history_item.get("message", "") or "")
            current["updated_at"] = history_item.get("updated_at")
            current["created_at"] = current.get("created_at") or history_item.get("created_at")
        state_path = project_dir / "state.json"
        if state_path.exists():
            try:
                state = _read_json(state_path)
            except Exception:
                state = {}
            if isinstance(state, dict):
                current["progress"] = int(state.get("progress", 0) or 0)
                state_message = str(state.get("message", "") or "")
                if state_message:
                    current["message"] = state_message
                state_updated_at = state.get("updated_at")
                if state_updated_at:
                    current["updated_at"] = state_updated_at
        if is_project_task_pause_requested(
            project_id=project_id,
            task_id=task_id,
            outputs_root=outputs_root,
        ):
            current["pause_requested"] = True
    return {
        "project_id": project_id,
        "current": current,
        "history": items[:50],
    }


def request_project_task_pause(project_id: str, outputs_root: Path = Path("outputs")) -> dict[str, Any]:
    project_dir = _project_dir(project_id, outputs_root)
    lock_path = project_dir / "task.lock"
    if not lock_path.exists():
        raise ValueError("No running task")
    lock = _read_lock(lock_path)
    control = {
        "project_id": project_id,
        "task_id": str(lock.get("task_id", "")),
        "stage": str(lock.get("stage", "unknown")),
        "action": "pause",
        "requested_at": utc_now(),
    }
    _write_json(_task_control_path(project_dir), control)
    lock["pause_requested"] = True
    return lock


def is_project_task_pause_requested(
    *,
    project_id: str,
    task_id: str,
    outputs_root: Path = Path("outputs"),
) -> bool:
    try:
        project_dir = _project_dir(project_id, outputs_root)
    except ProjectNotFoundError:
        return False
    control_path = _task_control_path(project_dir)
    if not control_path.exists():
        return False
    try:
        control = _read_json(control_path)
    except Exception:
        return False
    return (
        isinstance(control, dict)
        and str(control.get("action", "")) == "pause"
        and str(control.get("task_id", "")) == str(task_id)
    )


def finish_project_task_record(
    *,
    project_id: str,
    task_id: str,
    status: str,
    error: str | None = None,
    outputs_root: Path = Path("outputs"),
) -> None:
    if status not in TASK_FINAL_STATUSES:
        raise ValueError(f"Invalid task status: {status}")
    project_dir = _project_dir(project_id, outputs_root)
    history = _load_task_history(project_dir)
    items = history.setdefault("items", [])
    if not isinstance(items, list):
        items = []
        history["items"] = items
    now = utc_now()
    for item in items:
        if isinstance(item, dict) and str(item.get("task_id", "")) == str(task_id):
            item["status"] = status
            item["finished_at"] = now
            item["updated_at"] = now
            item["error"] = error
            _write_json(project_dir / "task_history.json", history)
            return
    items.append(
        {
            "project_id": project_id,
            "task_id": task_id,
            "stage": "unknown",
            "status": status,
            "message": "",
            "pid": os.getpid(),
            "created_at": now,
            "updated_at": now,
            "finished_at": now,
            "error": error,
        }
    )
    _write_json(project_dir / "task_history.json", history)


def release_project_task_lock(
    *,
    project_id: str,
    task_id: str,
    outputs_root: Path = Path("outputs"),
) -> None:
    guard_fd = _TASK_GUARDS.pop(task_id, None)
    try:
        _release_project_task_lock_file(project_id=project_id, task_id=task_id, outputs_root=outputs_root)
    finally:
        if guard_fd is not None:
            os.close(guard_fd)


def _release_project_task_lock_file(*, project_id: str, task_id: str, outputs_root: Path) -> None:
    project_dir = _project_dir(project_id, outputs_root)
    lock_path = project_dir / "task.lock"
    if not lock_path.exists():
        return
    current = _read_lock(lock_path)
    if str(current.get("task_id", "")) == str(task_id):
        lock_path.unlink(missing_ok=True)
        control_path = _task_control_path(project_dir)
        if control_path.exists():
            try:
                control = _read_json(control_path)
            except Exception:
                control = {}
            if isinstance(control, dict) and str(control.get("task_id", "")) == str(task_id):
                control_path.unlink(missing_ok=True)


def get_rule_library(rules_root: Path | None = None) -> dict[str, Any]:
    rules_root = rules_root or resolve_rule_repository().rules_root
    return {
        "hook": _load_rule_file(_rule_path("hook", rules_root)),
        "breakpoint": _load_rule_file(_rule_path("breakpoint", rules_root)),
    }


def update_rule_file(
    *,
    kind: str,
    payload: dict[str, Any],
    rules_root: Path | None = None,
) -> dict[str, Any]:
    rules_root = rules_root or resolve_rule_repository().rules_root
    path = _rule_path(kind, rules_root)
    normalized = _normalize_rule_payload(kind, payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(normalized, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return normalized


def get_workbench_rule_libraries(
    *,
    library_path: Path | None = None,
    rules_root: Path | None = None,
    repository: RuleRepository | None = None,
) -> dict[str, Any]:
    repository = repository or resolve_rule_repository(library_path=library_path, rules_root=rules_root)
    return _normalize_rule_libraries_payload(repository.load(), source_path=repository.library_path)


def initialize_workbench_rule_libraries(
    *,
    library_path: Path,
    rules_root: Path,
) -> dict[str, Any]:
    """Explicit setup helper; normal reads never manufacture a fallback library."""
    payload = {"libraries": _default_workbench_rule_libraries(rules_root)}
    _write_json(library_path, payload)
    return _normalize_rule_libraries_payload(payload, source_path=library_path)


def get_workbench_rule_library_options(
    *,
    library_path: Path | None = None,
    rules_root: Path | None = None,
) -> dict[str, Any]:
    data = get_workbench_rule_libraries(library_path=library_path, rules_root=rules_root)
    return {
        "libraries": [_rule_library_option(item) for item in data["libraries"]],
        "updated_at": data.get("updated_at"),
    }


def add_workbench_rule_library(
    *,
    name: str = "自定义名称",
    library_path: Path | None = None,
) -> dict[str, Any]:
    repository = resolve_rule_repository(library_path=library_path)
    data = get_workbench_rule_libraries(repository=repository)
    libraries = data["libraries"]
    next_number = _next_rule_library_number(libraries)
    library = _empty_workbench_rule_library(f"rule_{next_number}", len(libraries) + 1, name or "自定义名称")
    libraries.append(library)
    output = {"libraries": _renumber_rule_libraries(libraries), "updated_at": utc_now()}
    _write_json(repository.library_path, output)
    return output


def update_workbench_rule_library(
    *,
    library_id: str,
    payload: dict[str, Any],
    library_path: Path | None = None,
) -> dict[str, Any]:
    repository = resolve_rule_repository(library_path=library_path)
    data = get_workbench_rule_libraries(repository=repository)
    libraries = data["libraries"]
    target = _normalize_workbench_rule_library({**payload, "id": library_id})
    replaced = False
    for index, item in enumerate(libraries):
        if str(item.get("id", "")) == library_id:
            target["slot"] = int(item.get("slot", target.get("slot", index + 1)) or index + 1)
            libraries[index] = target
            replaced = True
            break
    if not replaced:
        libraries.append(target)
    output = {"libraries": _renumber_rule_libraries(libraries), "updated_at": utc_now()}
    _write_json(repository.library_path, output)
    return target


def delete_workbench_rule_library(
    *,
    library_id: str,
    library_path: Path | None = None,
) -> dict[str, Any]:
    repository = resolve_rule_repository(library_path=library_path)
    data = get_workbench_rule_libraries(repository=repository)
    libraries = [item for item in data["libraries"] if str(item.get("id", "")) != library_id]
    if len(libraries) == len(data["libraries"]):
        raise ValueError("Unknown rule library")
    if not libraries:
        raise ValueError("At least one rule library is required")
    output = {"libraries": _renumber_rule_libraries(libraries), "updated_at": utc_now()}
    _write_json(repository.library_path, output)
    return output


def apply_workbench_rule_library(
    *,
    library_id: str,
    library_path: Path | None = None,
    rules_root: Path | None = None,
) -> dict[str, Any]:
    repository = resolve_rule_repository(library_path=library_path, rules_root=rules_root)
    data = get_workbench_rule_libraries(repository=repository)
    library = next((item for item in data["libraries"] if str(item.get("id", "")) == library_id), None)
    if not library:
        raise RuleConfigurationError(
            f"Unknown rule library {library_id!r} in {repository.library_path}"
        )
    if not _strength_map_has_keywords(library.get("breakpoint", {})):
        raise ValueError("Selected rule library has no breakpoint keywords")
    hook_rules, breakpoint_rules = _rules_from_workbench_library(library)
    update_rule_file(kind="hook", payload=hook_rules, rules_root=repository.rules_root)
    update_rule_file(kind="breakpoint", payload=breakpoint_rules, rules_root=repository.rules_root)
    return {"library": library, "hook": hook_rules, "breakpoint": breakpoint_rules}


def materialize_workbench_rule_library(
    *,
    library_id: str,
    output_dir: Path,
    library_path: Path | None = None,
    rules_root: Path | None = None,
    repository: RuleRepository | None = None,
) -> dict[str, Any]:
    repository = repository or resolve_rule_repository(library_path=library_path, rules_root=rules_root)
    data = get_workbench_rule_libraries(repository=repository)
    library = next((item for item in data["libraries"] if str(item.get("id", "")) == library_id), None)
    if not library:
        raise RuleConfigurationError(
            f"Unknown rule library {library_id!r} in {repository.library_path}"
        )
    if not _strength_map_has_keywords(library.get("breakpoint", {})):
        raise ValueError("Selected rule library has no breakpoint keywords")
    hook_rules, breakpoint_rules = _rules_from_workbench_library(library)
    output_dir.mkdir(parents=True, exist_ok=True)
    hook_path = output_dir / "hook_rules.yaml"
    breakpoint_path = output_dir / "breakpoint_rules.yaml"
    hook_path.write_text(yaml.safe_dump(hook_rules, sort_keys=False, allow_unicode=True), encoding="utf-8")
    breakpoint_path.write_text(yaml.safe_dump(breakpoint_rules, sort_keys=False, allow_unicode=True), encoding="utf-8")
    meta = {
        "library": _rule_library_option(library),
        "hook_rules_path": str(hook_path),
        "breakpoint_rules_path": str(breakpoint_path),
        "materialized_at": utc_now(),
    }
    _write_json(output_dir / "rule_library.json", meta)
    return meta


def get_review_manifest(project_id: str, outputs_root: Path = Path("outputs")) -> dict[str, Any] | None:
    project_dir = _project_dir(project_id, outputs_root)
    manifest_path = _review_manifest_path(project_dir)
    if not manifest_path.exists():
        return None
    data = _read_json(manifest_path)
    return data if isinstance(data, dict) else None


def get_project_review(project_id: str, outputs_root: Path = Path("outputs")) -> dict[str, Any]:
    project_dir = _project_dir(project_id, outputs_root)
    clips = list_project_clips(project_id, outputs_root)
    manifest = get_review_manifest(project_id, outputs_root) or {}
    recipes = [item for item in manifest.get("recipes", []) if isinstance(item, dict)]
    recipe_by_id = {str(item.get("id", "")): item for item in recipes}
    signal_maps = _load_review_signal_maps(project_dir)
    decisions = _load_review_decisions(project_dir)
    decision_items = decisions.get("items", {})
    if not isinstance(decision_items, dict):
        decision_items = {}

    items: list[dict[str, Any]] = []
    for clip in clips:
        recipe_id = str(clip.get("recipe_id", ""))
        recipe = recipe_by_id.get(recipe_id, {})
        decision = decision_items.get(recipe_id, {})
        if not isinstance(decision, dict):
            decision = {}
        source_status = str(recipe.get("review_status") or "auto_pass")
        review_status = str(decision.get("status") or source_status)
        items.append(
            {
                "clip": clip,
                "recipe": recipe,
                "decision": decision or None,
                "review_status": review_status,
                "source_status": source_status,
                "priority_score": float(recipe.get("priority_score", 0) or 0),
                "coherence_score": int(recipe.get("coherence_score", 0) or 0),
                "duration_tier": str(recipe.get("duration_tier", "")),
                "review_reasons": list(recipe.get("review_reasons", []) or []),
                "signals": _review_signals(recipe, signal_maps),
            }
        )
    items.sort(key=lambda item: _review_sort_key(item))
    return {
        "project_id": project_id,
        "counts": _review_counts(items),
        "facets": _review_facets(items),
        "items": items,
        "decisions": decisions,
    }


def set_clip_review(
    *,
    project_id: str,
    clip_id: str,
    status: str,
    note: str = "",
    outputs_root: Path = Path("outputs"),
) -> dict[str, Any]:
    if status not in REVIEW_STATUSES:
        raise ValueError(f"Invalid review status: {status}")
    project_dir = _project_dir(project_id, outputs_root)
    clip = get_project_clip(project_id, clip_id, outputs_root)
    decisions = _load_review_decisions(project_dir)
    items = decisions.setdefault("items", {})
    if not isinstance(items, dict):
        items = {}
        decisions["items"] = items
    now = utc_now()
    existing = items.get(clip["recipe_id"], {})
    if not isinstance(existing, dict):
        existing = {}
    decision = {
        **existing,
        "recipe_id": clip["recipe_id"],
        "clip_id": clip["id"],
        "status": status,
        "note": note.strip(),
        "updated_at": now,
    }
    decisions["project_id"] = project_id
    decisions["updated_at"] = now
    items[clip["recipe_id"]] = decision
    _write_json(project_dir / "review_decisions.json", decisions)
    return decision


def batch_set_clip_review(
    *,
    project_id: str,
    clip_ids: list[str],
    status: str,
    note: str = "",
    outputs_root: Path = Path("outputs"),
) -> dict[str, Any]:
    if status not in REVIEW_STATUSES:
        raise ValueError(f"Invalid review status: {status}")
    updated = [
        set_clip_review(
            project_id=project_id,
            clip_id=clip_id,
            status=status,
            note=note,
            outputs_root=outputs_root,
        )
        for clip_id in clip_ids
    ]
    return {"updated": updated, "count": len(updated)}


def export_approved_clips(project_id: str, outputs_root: Path = Path("outputs")) -> dict[str, Any]:
    project_dir = _project_dir(project_id, outputs_root)
    review = get_project_review(project_id, outputs_root)
    approved_items = [item for item in review["items"] if item.get("review_status") == "approved"]
    if not approved_items:
        raise ValueError("No approved clips to export")

    export_dir = project_dir / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    zip_path = export_dir / f"{project_id}_approved_clips.zip"
    manifest_path = export_dir / "approved_manifest.json"

    manifest_records: list[dict[str, Any]] = []
    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for index, item in enumerate(approved_items, start=1):
            clip = item["clip"]
            clip_path = resolve_clip_path(project_id, str(clip["id"]), outputs_root)
            archive_name = f"{index:02d}_{clip_path.name}"
            archive.write(clip_path, arcname=archive_name)
            manifest_records.append(
                {
                    "archive_name": archive_name,
                    "clip": clip,
                    "recipe": item.get("recipe") or {},
                    "decision": item.get("decision") or {},
                    "priority_score": item.get("priority_score", 0),
                    "coherence_score": item.get("coherence_score", 0),
                    "review_reasons": item.get("review_reasons", []),
                }
            )

        manifest = {
            "project_id": project_id,
            "generated_at": utc_now(),
            "count": len(manifest_records),
            "clips": manifest_records,
        }
        manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        archive.writestr("approved_manifest.json", manifest_bytes)

    _write_json(manifest_path, manifest)
    return {
        "project_id": project_id,
        "count": len(manifest_records),
        "zip_path": str(zip_path),
        "manifest_path": str(manifest_path),
        "size": zip_path.stat().st_size,
        "download_url": f"/api/projects/{project_id}/exports/approved/download",
    }


def build_review_list_csv(
    project_id: str,
    outputs_root: Path = Path("outputs"),
    *,
    status: str = "all",
    risk: str = "all",
    hook: str = "all",
    breakpoint: str = "all",
) -> dict[str, Any]:
    _project_dir(project_id, outputs_root)
    filters = _normalize_review_export_filters(status=status, risk=risk, hook=hook, breakpoint=breakpoint)
    review = get_project_review(project_id, outputs_root)
    items = [
        item
        for item in review["items"]
        if _matches_review_export_filters(
            item,
            status=filters["status"],
            risk=filters["risk"],
            hook=filters["hook"],
            breakpoint=filters["breakpoint"],
        )
    ]
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=_review_csv_fields())
    writer.writeheader()
    for item in items:
        writer.writerow(_review_csv_row(project_id, item))
    filename_parts = [project_id, "review_list"]
    for key in ("status", "risk", "hook", "breakpoint"):
        if filters[key] != "all":
            filename_parts.append(filters[key])
    filename = f"{_safe_artifact_id('_'.join(filename_parts))}.csv"
    return {
        "project_id": project_id,
        "filename": filename,
        "count": len(items),
        "filters": filters,
        "content": "\ufeff" + output.getvalue(),
    }


def build_project_diagnostics_zip(
    project_id: str,
    outputs_root: Path = Path("outputs"),
    *,
    config_root: Path | None = None,
    runtime_log_path: Path | None = None,
) -> dict[str, Any]:
    config_root = config_root or drama_config_path("")
    runtime_log_path = runtime_log_path or drama_runtime_log_path()
    project_dir = _project_dir(project_id, outputs_root)
    archive_bytes = BytesIO()
    manifest: dict[str, Any] = {
        "project_id": project_id,
        "generated_at": utc_now(),
        "files": [],
        "skipped": [],
    }
    added: set[str] = set()

    with zipfile.ZipFile(archive_bytes, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in _iter_diagnostic_project_files(project_dir):
            _add_diagnostic_file(
                archive,
                source=path,
                archive_name=f"project/{path.relative_to(project_dir).as_posix()}",
                manifest=manifest,
                added=added,
            )
        for path in _iter_diagnostic_report_files(project_id, outputs_root):
            _add_diagnostic_file(
                archive,
                source=path,
                archive_name=f"reports/{path.name}",
                manifest=manifest,
                added=added,
            )
        for path in _iter_diagnostic_config_files(config_root):
            _add_diagnostic_file(
                archive,
                source=path,
                archive_name=f"config/{path.relative_to(config_root).as_posix()}",
                manifest=manifest,
                added=added,
            )
        if runtime_log_path.exists() and runtime_log_path.is_file():
            _add_diagnostic_file(
                archive,
                source=runtime_log_path,
                archive_name="server/uvicorn_8080.log",
                manifest=manifest,
                added=added,
            )

        manifest["count"] = len(manifest["files"])
        archive.writestr(
            "diagnostics_manifest.json",
            (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        )

    content = archive_bytes.getvalue()
    return {
        "project_id": project_id,
        "filename": f"{_safe_artifact_id(project_id)}_diagnostics.zip",
        "content": content,
        "size": len(content),
        "count": manifest["count"],
        "manifest": manifest,
    }


def resolve_approved_export_path(project_id: str, outputs_root: Path = Path("outputs")) -> Path:
    project_dir = _project_dir(project_id, outputs_root)
    zip_path = project_dir / "exports" / f"{project_id}_approved_clips.zip"
    if not zip_path.exists():
        raise ExportNotFoundError(project_id)
    return zip_path


def adjust_clip_timing(
    *,
    project_id: str,
    clip_id: str,
    start_delta_ms: int = 0,
    end_delta_ms: int = 0,
    note: str = "",
    outputs_root: Path = Path("outputs"),
    config_path: Path | None = None,
) -> dict[str, Any]:
    config_path = config_path or drama_config_path("settings.yaml")
    project_dir = _project_dir(project_id, outputs_root)
    clip = get_project_clip(project_id, clip_id, outputs_root)
    recipe = _get_recipe_for_clip(project_id, str(clip["recipe_id"]), outputs_root)
    subtitle_dir = _episode_subtitle_dir(project_dir)
    video_meta_path = _video_meta_path(project_dir)
    if not subtitle_dir.exists() or not video_meta_path.exists():
        raise ValueError("Project render inputs not found")

    decisions = _load_review_decisions(project_dir)
    items = decisions.setdefault("items", {})
    if not isinstance(items, dict):
        items = {}
        decisions["items"] = items
    decision = items.get(recipe.id, {})
    if not isinstance(decision, dict):
        decision = {}
    adjustment = decision.get("adjustment", {})
    if not isinstance(adjustment, dict):
        adjustment = {}
    start_offset_ms = int(adjustment.get("start_offset_ms", 0) or 0) + int(start_delta_ms)
    end_offset_ms = int(adjustment.get("end_offset_ms", 0) or 0) + int(end_delta_ms)

    video_meta = {item.episode: item for item in _load_video_meta(video_meta_path)}
    adjusted_recipe = _adjust_recipe(recipe, video_meta, start_offset_ms=start_offset_ms, end_offset_ms=end_offset_ms)
    minimum_duration_ms = _project_minimum_clip_duration_ms(project_dir)
    if adjusted_recipe.total_duration_ms < minimum_duration_ms:
        raise ValueError(
            f"Adjustment leaves clip shorter than the configured minimum "
            f"({minimum_duration_ms / 1000:g} seconds)"
        )
    subtitles = {item.episode: item for item in load_episode_subtitles(subtitle_dir)}
    settings = load_render_settings(config_path).model_copy(update={"burn_subtitles": False})
    rendered = render_recipe(
        recipe=adjusted_recipe,
        subtitles=subtitles,
        video_meta=video_meta,
        output_dir=project_dir,
        settings=settings,
        force=True,
    )
    rendered_record = rendered.model_dump() if hasattr(rendered, "model_dump") else dict(rendered)
    if int(rendered_record.get("duration_ms", 0) or 0) < minimum_duration_ms:
        raise ValueError(
            f"Rendered clip is shorter than the configured minimum "
            f"({minimum_duration_ms / 1000:g} seconds)"
        )
    _replace_render_manifest_record(project_dir, rendered_record)

    now = utc_now()
    decision = {
        **decision,
        "recipe_id": recipe.id,
        "clip_id": clip["id"],
        "status": str(decision.get("status") or _source_review_status(project_id, recipe.id, outputs_root)),
        "note": note.strip() or str(decision.get("note", "")),
        "updated_at": now,
        "adjustment": {
            "start_offset_ms": start_offset_ms,
            "end_offset_ms": end_offset_ms,
            "last_start_delta_ms": int(start_delta_ms),
            "last_end_delta_ms": int(end_delta_ms),
            "adjusted_duration_ms": adjusted_recipe.total_duration_ms,
            "updated_at": now,
        },
    }
    decisions["project_id"] = project_id
    decisions["updated_at"] = now
    items[recipe.id] = decision
    _write_json(project_dir / "review_decisions.json", decisions)

    return {
        "clip_id": clip["id"],
        "recipe_id": recipe.id,
        "rendered": rendered_record,
        "adjustment": decision["adjustment"],
        "decision": decision,
    }


def _project_summary(project_dir: Path) -> dict[str, Any] | None:
    state_path = project_dir / "state.json"
    render_manifest_path = _first_existing(project_dir / "render_manifest.json", project_dir / "render" / "render_manifest.json")
    review_manifest_path = _review_manifest_path(project_dir)

    status = "unknown"
    current_stage = None
    progress = 0
    message = ""
    updated_at = None
    created_at = None
    clip_count = 0
    needs_review = 0
    render_recipe_ids: set[str] = set()
    metadata = _project_metadata(project_dir)

    if state_path.exists():
        state = _read_json(state_path)
        status = str(state.get("status", "unknown"))
        current_stage = state.get("current_stage")
        progress = int(state.get("progress", 0) or 0)
        message = str(state.get("message", ""))
        created_at = state.get("created_at")
        updated_at = state.get("updated_at")

    if render_manifest_path.exists():
        render_records = _read_json(render_manifest_path)
        if isinstance(render_records, list):
            clip_count = len(render_records)
            render_recipe_ids = {str(item.get("recipe_id", "")) for item in render_records if isinstance(item, dict)}
            if status == "unknown":
                status = "completed"
                current_stage = "render"
                progress = 100
                message = f"Rendered {clip_count} clip(s)"

    if review_manifest_path.exists():
        review_manifest = _read_json(review_manifest_path)
        if isinstance(review_manifest, dict):
            if not render_manifest_path.exists() and not clip_count:
                clip_count = int(review_manifest.get("total_recipes", clip_count) or clip_count)
            counts = review_manifest.get("counts", {})
            if isinstance(counts, dict):
                by_status = counts.get("by_status", {})
                if isinstance(by_status, dict):
                    needs_review = int(by_status.get("needs_review", 0) or 0)
            review_counts = _review_counts_from_manifest(
                project_dir,
                review_manifest,
                recipe_ids=render_recipe_ids or None,
            )
            if review_counts:
                needs_review = int(review_counts.get("needs_review", needs_review) or 0)
            if status == "unknown":
                status = "completed"
                current_stage = "variant"
                progress = 82
                message = f"Generated {clip_count} clip recipe(s)"

    if status == "unknown":
        return None

    return {
        "id": project_dir.name,
        "name": metadata.get("name") or metadata.get("display_name") or project_dir.name,
        "display_name": metadata.get("display_name") or metadata.get("name") or project_dir.name,
        "drama_id": metadata.get("drama_id") or "",
        "drama_name": metadata.get("drama_name") or "",
        "asset_code": metadata.get("asset_code") or "",
        "created_by": metadata.get("created_by") or "",
        "created_at": metadata.get("created_at") or created_at,
        "status": status,
        "current_stage": current_stage,
        "progress": progress,
        "message": message,
        "clip_count": clip_count,
        "needs_review": needs_review,
        "updated_at": updated_at,
        "path": str(project_dir),
    }


def _project_metadata(project_dir: Path) -> dict[str, Any]:
    metadata_path = project_dir / "project_meta.json"
    if not metadata_path.exists():
        return {
            "id": project_dir.name,
            "name": project_dir.name,
            "display_name": project_dir.name,
            "drama_id": "",
            "drama_name": "",
            "asset_code": "",
            "created_by": "",
            "created_at": None,
        }
    data = _read_json(metadata_path)
    if not isinstance(data, dict):
        data = {}
    display_name = str(data.get("display_name") or data.get("name") or project_dir.name)
    return {
        "id": project_dir.name,
        "name": display_name,
        "display_name": display_name,
        "drama_id": str(data.get("drama_id", "") or ""),
        "drama_name": str(data.get("drama_name", "") or ""),
        "asset_code": str(data.get("asset_code", "") or ""),
        "created_by": str(data.get("created_by", "") or ""),
        "created_at": data.get("created_at"),
    }


def _default_workbench_rule_libraries(rules_root: Path) -> list[dict[str, Any]]:
    current = get_rule_library(rules_root)
    first = _library_from_current_rules(current, slot=1, name="默认规则")
    return [first]


def _library_from_current_rules(current: dict[str, Any], *, slot: int, name: str) -> dict[str, Any]:
    hook_patterns = ((current.get("hook") or {}).get("patterns") or {}) if isinstance(current.get("hook"), dict) else {}
    breakpoint_patterns = (
        ((current.get("breakpoint") or {}).get("patterns") or {}) if isinstance(current.get("breakpoint"), dict) else {}
    )
    hook = _empty_strength_map()
    breakpoint = _empty_strength_map()
    for config in hook_patterns.values():
        if not isinstance(config, dict):
            continue
        strength = str(max(1, min(5, int(config.get("star", 3) or 3))))
        hook[strength].extend(str(item) for item in config.get("keywords", []) if item)
        for group_strength, items in (config.get("keyword_groups", {}) or {}).items():
            group_key = str(max(1, min(5, int(group_strength))))
            if isinstance(items, str):
                items = items.splitlines()
            if isinstance(items, list):
                hook[group_key].extend(str(item) for item in items if item)
    for config in breakpoint_patterns.values():
        if not isinstance(config, dict):
            continue
        strength = str(max(1, min(5, int(config.get("star", 3) or 3))))
        breakpoint[strength].extend(str(item) for item in config.get("keywords", []) if item)
        for group_strength, items in (config.get("keyword_groups", {}) or {}).items():
            group_key = str(max(1, min(5, int(group_strength))))
            if isinstance(items, str):
                items = items.splitlines()
            if isinstance(items, list):
                breakpoint[group_key].extend(str(item) for item in items if item)
    return _normalize_workbench_rule_library(
        {
            "id": f"rule_{slot}",
            "slot": slot,
            "name": name,
            "hook": hook,
            "breakpoint": breakpoint,
        }
    )


def _empty_workbench_rule_library(library_id: str, slot: int, name: str) -> dict[str, Any]:
    return {
        "id": library_id,
        "slot": slot,
        "name": name,
        "hook": _empty_strength_map(),
        "breakpoint": _empty_strength_map(),
    }


def _empty_strength_map() -> dict[str, list[str]]:
    return {str(level): [] for level in range(5, 0, -1)}


def _normalize_rule_libraries_payload(data: dict[str, Any], *, source_path: Path | None = None) -> dict[str, Any]:
    libraries = [_normalize_workbench_rule_library(item) for item in data.get("libraries", []) if isinstance(item, dict)]
    if not libraries:
        location = f": {Path(source_path).resolve()}" if source_path is not None else ""
        raise RuleConfigurationError(f"Rule library has no valid configured libraries{location}")
    libraries = _renumber_rule_libraries(libraries)
    return {"libraries": libraries, "updated_at": data.get("updated_at")}


def _normalize_workbench_rule_library(item: dict[str, Any]) -> dict[str, Any]:
    library_id = str(item.get("id") or "rule_1")
    slot = int(item.get("slot") or (int(library_id.rsplit("_", 1)[-1]) if library_id.rsplit("_", 1)[-1].isdigit() else 1))
    name = str(item.get("name") or "自定义名称").strip() or "自定义名称"
    return {
        "id": library_id,
        "slot": max(1, slot),
        "name": name,
        "hook": _normalize_strength_map(item.get("hook", {})),
        "breakpoint": _normalize_strength_map(item.get("breakpoint", {})),
        "updated_at": item.get("updated_at") or utc_now(),
    }


def _rule_library_option(item: dict[str, Any]) -> dict[str, Any]:
    normalized = _normalize_workbench_rule_library(item)
    return {
        "id": normalized["id"],
        "slot": normalized["slot"],
        "name": normalized["name"],
        "has_breakpoint_keywords": _strength_map_has_keywords(normalized.get("breakpoint", {})),
        "updated_at": normalized.get("updated_at"),
    }


def _renumber_rule_libraries(libraries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = [_normalize_workbench_rule_library(item) for item in libraries]
    normalized.sort(key=lambda item: (int(item.get("slot", 999) or 999), str(item.get("id", ""))))
    for index, item in enumerate(normalized, start=1):
        item["slot"] = index
    return normalized


def _next_rule_library_number(libraries: list[dict[str, Any]]) -> int:
    numbers = []
    for item in libraries:
        suffix = str(item.get("id", "")).rsplit("_", 1)[-1]
        if suffix.isdigit():
            numbers.append(int(suffix))
    return (max(numbers) if numbers else len(libraries)) + 1


def _normalize_strength_map(value: Any) -> dict[str, list[str]]:
    output = _empty_strength_map()
    if not isinstance(value, dict):
        return output
    for level in output:
        raw_items = value.get(level) or value.get(int(level)) or []
        if isinstance(raw_items, str):
            raw_items = raw_items.splitlines()
        if not isinstance(raw_items, list):
            raw_items = []
        output[level] = _unique_strings(raw_items)
    return output


def _strength_map_has_keywords(value: Any) -> bool:
    strength_map = _normalize_strength_map(value)
    return any(keyword for items in strength_map.values() for keyword in items)


def _rules_from_workbench_library(library: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    hook = _normalize_strength_map(library.get("hook", {}))
    breakpoint = _normalize_strength_map(library.get("breakpoint", {}))
    hook_rules = {
        "patterns": {
            "emotion": {"star": 5, "keywords": hook["5"], "false_positive": ["phone is dead", "dead end"]},
            "identity": {"star": 4, "keywords": hook["4"]},
            "suspense": {
                "star": 3,
                "keywords": hook["3"],
                "keyword_groups": {"2": hook["2"], "1": hook["1"]},
                "ellipsis_patterns": ["...", "?"],
            },
            "supernatural": {"star": 5, "keywords": []},
            "visual": {"star": 4, "silence_gap_ms": 3000, "needs_visual_confirm": True},
        },
        "strong_tension_keywords": _unique_strings(hook["5"] + breakpoint["5"]),
        "weak_tension_keywords": [],
    }
    breakpoint_rules = {
        "patterns": {
            "sudden_action": {"star": 5, "keywords": breakpoint["5"]},
            "identity_expose": {"star": 4, "keywords": breakpoint["4"]},
            "suspense_reveal": {"star": 3, "keywords": breakpoint["3"]},
            "relation_shift": {"star": 2, "keywords": breakpoint["2"], "keyword_groups": {"1": breakpoint["1"]}},
        },
        "false_positive": ["no problem", "no worries"],
    }
    return hook_rules, breakpoint_rules


def _clip_summary(project_id: str, record: dict[str, Any]) -> dict[str, Any]:
    output_path = str(record.get("output_path", ""))
    clip_id = Path(output_path).stem if output_path else str(record.get("recipe_id", ""))
    recipe_id = str(record.get("recipe_id", clip_id))
    return {
        "id": clip_id,
        "project_id": project_id,
        "recipe_id": recipe_id,
        "duration_ms": int(record.get("duration_ms", 0) or 0),
        "width": int(record.get("width", 0) or 0),
        "height": int(record.get("height", 0) or 0),
        "subtitle_count": int(record.get("subtitle_count", 0) or 0),
        "segment_count": int(record.get("segment_count", 0) or 0),
        "status": str(record.get("status", "")),
        "warnings": list(record.get("warnings", []) or []),
        "output_path": output_path,
        "download_url": f"/api/projects/{project_id}/clips/{clip_id}/download",
        "preview_url": f"/api/projects/{project_id}/clips/{clip_id}/preview",
    }


def _load_review_signal_maps(project_dir: Path) -> dict[str, Any]:
    hooks = _read_json_list(_hook_candidates_path(project_dir))
    breakpoints = _read_json_list(_breakpoint_candidates_path(project_dir))
    coherence_checks = _read_json_list(_coherence_checks_path(project_dir))
    return {
        "hooks": {str(item.get("id", "")): item for item in hooks if isinstance(item, dict)},
        "breakpoints": {str(item.get("id", "")): item for item in breakpoints if isinstance(item, dict)},
        "coherence": {
            (int(item.get("hook_episode", 0) or 0), int(item.get("breakpoint_episode", 0) or 0)): item
            for item in coherence_checks
            if isinstance(item, dict)
        },
    }


def _review_signals(recipe: dict[str, Any], signal_maps: dict[str, Any]) -> dict[str, Any]:
    hook = signal_maps.get("hooks", {}).get(str(recipe.get("hook_id", "")))
    breakpoint = signal_maps.get("breakpoints", {}).get(str(recipe.get("breakpoint_id", "")))
    hook_episode = int(hook.get("episode", 0) or 0) if isinstance(hook, dict) else _recipe_edge_episode(recipe, first=True)
    breakpoint_episode = (
        int(breakpoint.get("episode", 0) or 0) if isinstance(breakpoint, dict) else _recipe_edge_episode(recipe, first=False)
    )
    coherence = signal_maps.get("coherence", {}).get((hook_episode, breakpoint_episode))
    risk_flags = _unique_strings(
        [
            *list(recipe.get("review_reasons", []) or []),
            *(hook.get("risk_flags", []) if isinstance(hook, dict) else []),
            *(breakpoint.get("risk_flags", []) if isinstance(breakpoint, dict) else []),
            *(coherence.get("review_reasons", []) if isinstance(coherence, dict) else []),
            *(["needs_visual_confirm"] if isinstance(hook, dict) and hook.get("needs_visual_confirm") else []),
        ]
    )
    return {
        "hook": _compact_hook_signal(hook) if isinstance(hook, dict) else None,
        "breakpoint": _compact_breakpoint_signal(breakpoint) if isinstance(breakpoint, dict) else None,
        "coherence": _compact_coherence_signal(coherence) if isinstance(coherence, dict) else None,
        "risk_flags": risk_flags,
    }


def _compact_hook_signal(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(item.get("id", "")),
        "episode": int(item.get("episode", 0) or 0),
        "time_ms": int(item.get("time_ms", 0) or 0),
        "pattern": str(item.get("pattern", "")),
        "star": int(item.get("star", 0) or 0),
        "matched_keywords": list(item.get("matched_keywords", []) or []),
        "text": str(item.get("hook_text", "")),
        "followup_text": str(item.get("followup_text", "")),
        "followup_tension": str(item.get("followup_tension", "")),
        "needs_visual_confirm": bool(item.get("needs_visual_confirm", False)),
        "risk_flags": list(item.get("risk_flags", []) or []),
    }


def _compact_breakpoint_signal(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(item.get("id", "")),
        "episode": int(item.get("episode", 0) or 0),
        "time_ms": int(item.get("time_ms", 0) or 0),
        "pattern": str(item.get("pattern", "")),
        "star": int(item.get("star", 0) or 0),
        "matched_keywords": list(item.get("matched_keywords", []) or []),
        "text": str(item.get("breakpoint_text", "")),
        "risk_flags": list(item.get("risk_flags", []) or []),
    }


def _compact_coherence_signal(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "score": int(item.get("coherence_score", 0) or 0),
        "method": str(item.get("method", "")),
        "review_status": str(item.get("review_status", "")),
        "review_reasons": list(item.get("review_reasons", []) or []),
        "shared_characters": list(item.get("shared_characters", []) or []),
        "shared_keywords": list(item.get("shared_keywords", []) or []),
        "evidence": str(item.get("evidence", "")),
    }


def _recipe_edge_episode(recipe: dict[str, Any], *, first: bool) -> int:
    segments = recipe.get("segments", [])
    if not isinstance(segments, list) or not segments:
        return 0
    segment = segments[0] if first else segments[-1]
    return int(segment.get("episode", 0) or 0) if isinstance(segment, dict) else 0


def _project_dir(project_id: str, outputs_root: Path) -> Path:
    if "/" in project_id or "\\" in project_id or project_id in {"", ".", ".."}:
        raise ProjectNotFoundError(project_id)
    project_dir = outputs_root / project_id
    if not project_dir.exists() or not project_dir.is_dir():
        raise ProjectNotFoundError(project_id)
    return project_dir


def _input_project_dir(project_id: str, input_root: Path) -> Path:
    if "/" in project_id or "\\" in project_id or project_id in {"", ".", ".."}:
        raise ProjectNotFoundError(project_id)
    input_dir = input_root / project_id
    if not input_dir.exists() or not input_dir.is_dir():
        raise ProjectNotFoundError(project_id)
    return input_dir


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_json_list(path: Path) -> list[Any]:
    if not path.exists():
        return []
    try:
        data = _read_json(path)
    except Exception:
        return []
    return data if isinstance(data, list) else []


def _write_json(path: Path, data: object) -> None:
    atomic_write_json(path, data)


def _read_yaml_dict(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _write_yaml(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _render_presets_from_config(data: dict[str, Any]) -> dict[str, Any]:
    raw = data.get("render_presets", {})
    raw = raw if isinstance(raw, dict) else {}
    raw_profiles = raw.get("profiles", {})
    raw_profiles = raw_profiles if isinstance(raw_profiles, dict) else {}
    profiles = {
        key: _normalize_render_profile(value, fallback=DEFAULT_RENDER_PRESETS.get(key, {}))
        for key, value in {**DEFAULT_RENDER_PRESETS, **raw_profiles}.items()
        if isinstance(value, dict)
    }
    selected = str(raw.get("selected") or data.get("render", {}).get("output_preset") or "tiktok_720p")
    return {
        "selected": selected if selected in profiles else "tiktok_720p",
        "profiles": profiles,
    }


def _normalize_render_profile(value: dict[str, Any], *, fallback: dict[str, Any]) -> dict[str, Any]:
    profile = {**fallback, **value}
    allowed = [
        "label",
        "target_width",
        "target_height",
        "fit_mode",
        "target_fps",
        "video_codec",
        "crf",
        "video_bitrate",
        "maxrate",
        "bufsize",
        "preset",
        "audio_codec",
        "audio_bitrate",
    ]
    return {key: profile.get(key) for key in allowed if key in profile}


def _load_local_settings(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = _read_json(path)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _load_task_history(project_dir: Path) -> dict[str, Any]:
    path = project_dir / "task_history.json"
    if not path.exists():
        return {"project_id": project_dir.name, "items": []}
    try:
        data = _read_json(path)
    except Exception:
        return {"project_id": project_dir.name, "items": []}
    if not isinstance(data, dict):
        return {"project_id": project_dir.name, "items": []}
    data.setdefault("project_id", project_dir.name)
    if not isinstance(data.get("items"), list):
        data["items"] = []
    return data


def _task_control_path(project_dir: Path) -> Path:
    return project_dir / "task_control.json"


def _record_task_started(project_dir: Path, lock: dict[str, Any], *, message: str) -> None:
    history = _load_task_history(project_dir)
    items = history.setdefault("items", [])
    if not isinstance(items, list):
        items = []
        history["items"] = items
    now = utc_now()
    task_id = str(lock.get("task_id", ""))
    existing = next((item for item in items if isinstance(item, dict) and str(item.get("task_id", "")) == task_id), None)
    record = {
        "project_id": str(lock.get("project_id", project_dir.name)),
        "task_id": task_id,
        "stage": str(lock.get("stage", "unknown")),
        "status": "running",
        "message": message,
        "pid": int(lock.get("pid", os.getpid()) or os.getpid()),
        "created_at": str(lock.get("created_at", now)),
        "updated_at": now,
        "finished_at": None,
        "error": None,
    }
    if existing is not None:
        existing.update(record)
    else:
        items.insert(0, record)
    del items[50:]
    _write_json(project_dir / "task_history.json", history)


def _llm_status(local_settings_path: Path) -> dict[str, Any]:
    local = _load_local_settings(local_settings_path)
    llm = local.get("llm", {})
    if not isinstance(llm, dict):
        llm = {}
    local_key = str(llm.get("api_key", "") or "").strip()
    env_key = str(os.getenv("LLM_API_KEY", "") or "").strip()
    api_key = local_key or env_key
    source = "local" if local_key else ("environment" if env_key else "none")
    return {
        "configured": bool(api_key),
        "source": source,
        "masked_key": _mask_secret(api_key),
        "base_url": str(os.getenv("LLM_BASE_URL") or llm.get("base_url") or "https://api.openai.com/v1").rstrip("/"),
        "model": str(os.getenv("LLM_MODEL") or llm.get("model") or "gpt-4.1-mini"),
    }


def _mask_secret(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:4]}...{text[-4:]}"


def _check_payload(result: CheckResult) -> dict[str, Any]:
    return {
        "name": result.name,
        "ok": result.ok,
        "detail": result.detail,
    }


def _load_review_decisions(project_dir: Path) -> dict[str, Any]:
    path = project_dir / "review_decisions.json"
    if not path.exists():
        return {"project_id": project_dir.name, "updated_at": None, "items": {}}
    data = _read_json(path)
    if not isinstance(data, dict):
        return {"project_id": project_dir.name, "updated_at": None, "items": {}}
    data.setdefault("project_id", project_dir.name)
    data.setdefault("updated_at", None)
    data.setdefault("items", {})
    return data


def _read_lock(lock_path: Path) -> dict[str, Any]:
    if not lock_path.exists():
        return {}
    try:
        data = _read_json(lock_path)
    except Exception:
        return {"raw": lock_path.read_text(encoding="utf-8", errors="replace")}
    return data if isinstance(data, dict) else {}


def _project_failed(project_dir: Path) -> bool:
    state_path = project_dir / "state.json"
    if not state_path.exists():
        return False
    data = _read_json(state_path)
    return isinstance(data, dict) and str(data.get("status", "")) == "failed"


def _rule_path(kind: str, rules_root: Path) -> Path:
    if kind == "hook":
        return rules_root / "hook_rules.yaml"
    if kind == "breakpoint":
        return rules_root / "breakpoint_rules.yaml"
    raise ValueError(f"Invalid rule kind: {kind}")


def _load_rule_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"patterns": {}}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {"patterns": {}}


def _normalize_rule_payload(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    if kind not in RULE_KINDS:
        raise ValueError(f"Invalid rule kind: {kind}")
    if not isinstance(payload, dict):
        raise ValueError("Rule payload must be an object")
    patterns = payload.get("patterns")
    if not isinstance(patterns, dict):
        raise ValueError("Rule payload must include patterns")
    if kind == "hook":
        return _normalize_hook_rules(payload, patterns)
    return _normalize_breakpoint_rules(payload, patterns)


def _normalize_hook_rules(payload: dict[str, Any], patterns: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(patterns) - set(HOOK_PATTERN_ORDER))
    if unknown:
        raise ValueError(f"Unsupported hook pattern: {unknown[0]}")
    normalized_patterns: dict[str, Any] = {}
    for pattern in HOOK_PATTERN_ORDER:
        config = patterns.get(pattern, {})
        if not isinstance(config, dict):
            raise ValueError(f"Pattern config must be an object: {pattern}")
        item: dict[str, Any] = {"star": _rule_star(config.get("star", 4 if pattern != "suspense" else 3))}
        if pattern == "visual":
            item["silence_gap_ms"] = _positive_int(config.get("silence_gap_ms", 3000), "silence_gap_ms")
            item["needs_visual_confirm"] = bool(config.get("needs_visual_confirm", True))
        else:
            item["keywords"] = _string_list(config.get("keywords", []), f"{pattern}.keywords")
            keyword_groups = _normalize_rule_keyword_groups(config.get("keyword_groups", {}), f"{pattern}.keyword_groups")
            if keyword_groups:
                item["keyword_groups"] = keyword_groups
            if pattern == "emotion":
                item["false_positive"] = _string_list(config.get("false_positive", []), f"{pattern}.false_positive")
            if pattern == "suspense":
                item["ellipsis_patterns"] = _string_list(config.get("ellipsis_patterns", []), f"{pattern}.ellipsis_patterns")
        normalized_patterns[pattern] = item
    return {
        "patterns": normalized_patterns,
        "strong_tension_keywords": _string_list(payload.get("strong_tension_keywords", []), "strong_tension_keywords"),
        "weak_tension_keywords": _string_list(payload.get("weak_tension_keywords", []), "weak_tension_keywords"),
    }


def _normalize_breakpoint_rules(payload: dict[str, Any], patterns: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(patterns) - set(BREAKPOINT_PATTERN_ORDER))
    if unknown:
        raise ValueError(f"Unsupported breakpoint pattern: {unknown[0]}")
    normalized_patterns: dict[str, Any] = {}
    for pattern in BREAKPOINT_PATTERN_ORDER:
        config = patterns.get(pattern, {})
        if not isinstance(config, dict):
            raise ValueError(f"Pattern config must be an object: {pattern}")
        normalized_patterns[pattern] = {
            "star": _rule_star(config.get("star", 4 if pattern != "relation_shift" else 3)),
            "keywords": _string_list(config.get("keywords", []), f"{pattern}.keywords"),
        }
        keyword_groups = _normalize_rule_keyword_groups(config.get("keyword_groups", {}), f"{pattern}.keyword_groups")
        if keyword_groups:
            normalized_patterns[pattern]["keyword_groups"] = keyword_groups
    return {
        "patterns": normalized_patterns,
        "false_positive": _string_list(payload.get("false_positive", []), "false_positive"),
    }


def _rule_star(value: Any) -> int:
    try:
        star = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Rule star must be an integer") from exc
    if star < 1 or star > 5:
        raise ValueError("Rule star must be between 1 and 5")
    return star


def _normalize_rule_keyword_groups(value: Any, field: str) -> dict[str, list[str]]:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    output: dict[str, list[str]] = {}
    for raw_star, raw_items in value.items():
        star = _rule_star(raw_star)
        items = _string_list(raw_items, f"{field}.{star}")
        if items:
            output[str(star)] = items
    return output


def _positive_int(value: Any, field: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an integer") from exc
    if number < 0:
        raise ValueError(f"{field} must be >= 0")
    return number


def _string_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list")
    output: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = str(item).strip()
        if not text or text in seen:
            continue
        output.append(text)
        seen.add(text)
    return output


def _review_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts = {status: 0 for status in ["needs_review", "auto_pass", "approved", "rejected"]}
    for item in items:
        status = str(item.get("review_status", "auto_pass"))
        counts[status] = counts.get(status, 0) + 1
    counts["total"] = len(items)
    return counts


def _review_facets(items: list[dict[str, Any]]) -> dict[str, Any]:
    risk_flags: Counter[str] = Counter()
    hook_patterns: Counter[str] = Counter()
    breakpoint_patterns: Counter[str] = Counter()
    has_risk = 0
    high_risk = 0
    for item in items:
        signals = item.get("signals", {})
        if not isinstance(signals, dict):
            signals = {}
        risks = _review_item_risk_flags(item)
        if risks:
            has_risk += 1
            risk_flags.update(risks)
        if _is_high_risk_review_item(item):
            high_risk += 1
        hook = signals.get("hook")
        if isinstance(hook, dict) and hook.get("pattern"):
            hook_patterns[str(hook["pattern"])] += 1
        breakpoint = signals.get("breakpoint")
        if isinstance(breakpoint, dict) and breakpoint.get("pattern"):
            breakpoint_patterns[str(breakpoint["pattern"])] += 1
    return {
        "risk_flags": dict(sorted(risk_flags.items())),
        "hook_patterns": dict(sorted(hook_patterns.items())),
        "breakpoint_patterns": dict(sorted(breakpoint_patterns.items())),
        "has_risk": has_risk,
        "high_risk": high_risk,
    }


def _normalize_review_export_filters(*, status: str, risk: str, hook: str, breakpoint: str) -> dict[str, str]:
    filters = {
        "status": str(status or "all").strip() or "all",
        "risk": str(risk or "all").strip() or "all",
        "hook": str(hook or "all").strip() or "all",
        "breakpoint": str(breakpoint or "all").strip() or "all",
    }
    if filters["status"] != "all" and filters["status"] not in REVIEW_STATUSES:
        raise ValueError("Invalid review status filter")
    if filters["hook"] != "all" and filters["hook"] not in HOOK_PATTERN_ORDER:
        raise ValueError("Invalid hook filter")
    if filters["breakpoint"] != "all" and filters["breakpoint"] not in BREAKPOINT_PATTERN_ORDER:
        raise ValueError("Invalid breakpoint filter")
    for key, value in filters.items():
        if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
            raise ValueError(f"Invalid {key} filter")
    return filters


def _matches_review_export_filters(
    item: dict[str, Any],
    *,
    status: str,
    risk: str,
    hook: str,
    breakpoint: str,
) -> bool:
    if status != "all" and str(item.get("review_status", "")) != status:
        return False
    risks = _review_item_risk_flags(item)
    if risk == "has_risk" and not risks:
        return False
    if risk == "high_risk" and not _is_high_risk_review_item(item):
        return False
    if risk not in {"all", "has_risk", "high_risk"} and risk not in risks:
        return False
    signals = item.get("signals", {})
    if not isinstance(signals, dict):
        signals = {}
    hook_signal = signals.get("hook")
    if hook != "all" and (not isinstance(hook_signal, dict) or str(hook_signal.get("pattern", "")) != hook):
        return False
    breakpoint_signal = signals.get("breakpoint")
    if breakpoint != "all" and (
        not isinstance(breakpoint_signal, dict) or str(breakpoint_signal.get("pattern", "")) != breakpoint
    ):
        return False
    return True


def _review_item_risk_flags(item: dict[str, Any]) -> list[str]:
    signals = item.get("signals", {})
    if not isinstance(signals, dict):
        signals = {}
    return [str(value) for value in signals.get("risk_flags", []) if value]


def _is_high_risk_review_item(item: dict[str, Any]) -> bool:
    return (
        str(item.get("review_status", "")) == "needs_review"
        or len(_review_item_risk_flags(item)) >= 2
        or int(item.get("coherence_score", 10) or 10) < 7
    )


def _review_csv_fields() -> list[str]:
    return [
        "成片ID",
        "方案ID",
        "审核状态",
        "来源状态",
        "时长秒",
        "段数",
        "优先级",
        "连贯性",
        "时长档",
        "Hook类型",
        "Hook集数",
        "Hook时间",
        "Hook星级",
        "Hook文本",
        "断点类型",
        "断点集数",
        "断点时间",
        "断点星级",
        "断点文本",
        "风险标签",
        "审核原因",
        "片段",
        "下载地址",
    ]


def _review_csv_row(project_id: str, item: dict[str, Any]) -> dict[str, Any]:
    clip = item.get("clip", {})
    if not isinstance(clip, dict):
        clip = {}
    recipe = item.get("recipe", {})
    if not isinstance(recipe, dict):
        recipe = {}
    signals = item.get("signals", {})
    if not isinstance(signals, dict):
        signals = {}
    hook = signals.get("hook") if isinstance(signals.get("hook"), dict) else {}
    breakpoint = signals.get("breakpoint") if isinstance(signals.get("breakpoint"), dict) else {}
    clip_id = str(clip.get("id", ""))
    return {
        "成片ID": clip_id,
        "方案ID": str(clip.get("recipe_id") or recipe.get("id") or ""),
        "审核状态": str(item.get("review_status", "")),
        "来源状态": str(item.get("source_status", "")),
        "时长秒": round(int(clip.get("duration_ms", 0) or 0) / 1000, 3),
        "段数": int(clip.get("segment_count", 0) or 0),
        "优先级": float(item.get("priority_score", 0) or 0),
        "连贯性": int(item.get("coherence_score", 0) or 0),
        "时长档": str(item.get("duration_tier", "")),
        "Hook类型": str(hook.get("pattern", "")),
        "Hook集数": int(hook.get("episode", 0) or 0),
        "Hook时间": _format_ms_for_csv(hook.get("time_ms", 0)),
        "Hook星级": int(hook.get("star", 0) or 0),
        "Hook文本": str(hook.get("text", "")),
        "断点类型": str(breakpoint.get("pattern", "")),
        "断点集数": int(breakpoint.get("episode", 0) or 0),
        "断点时间": _format_ms_for_csv(breakpoint.get("time_ms", 0)),
        "断点星级": int(breakpoint.get("star", 0) or 0),
        "断点文本": str(breakpoint.get("text", "")),
        "风险标签": ";".join(_review_item_risk_flags(item)),
        "审核原因": ";".join(str(value) for value in item.get("review_reasons", []) if value),
        "片段": _format_segments_for_csv(recipe.get("segments", [])),
        "下载地址": f"/api/projects/{project_id}/clips/{clip_id}/download" if clip_id else "",
    }


def _format_ms_for_csv(value: Any) -> str:
    try:
        milliseconds = int(value or 0)
    except (TypeError, ValueError):
        milliseconds = 0
    seconds = milliseconds // 1000
    return f"{seconds // 60:02d}:{seconds % 60:02d}.{milliseconds % 1000:03d}"


def _format_segments_for_csv(segments: Any) -> str:
    if not isinstance(segments, list):
        return ""
    parts = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        episode = int(segment.get("episode", 0) or 0)
        start = _format_ms_for_csv(segment.get("start_ms", 0))
        end = _format_ms_for_csv(segment.get("end_ms", 0))
        parts.append(f"EP{episode:02d} {start}-{end}")
    return " | ".join(parts)


def _iter_diagnostic_project_files(project_dir: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(item for item in project_dir.rglob("*") if item.is_file()):
        relative = path.relative_to(project_dir)
        if any(part in DIAGNOSTIC_EXCLUDED_DIRS for part in relative.parts):
            continue
        if path.suffix.lower() not in DIAGNOSTIC_TEXT_EXTENSIONS:
            continue
        files.append(path)
    return files


def _iter_diagnostic_report_files(project_id: str, outputs_root: Path) -> list[Path]:
    if not outputs_root.exists():
        return []
    prefixes = {project_id, _base_project_id(project_id)}
    patterns = {f"{prefix}*_run_report.md" for prefix in prefixes if prefix}
    files: dict[str, Path] = {}
    for pattern in patterns:
        for path in outputs_root.glob(pattern):
            if path.is_file():
                files[path.name] = path
    return [files[name] for name in sorted(files)]


def _iter_diagnostic_config_files(config_root: Path) -> list[Path]:
    if not config_root.exists():
        return []
    files: list[Path] = []
    for path in sorted(item for item in config_root.rglob("*") if item.is_file()):
        relative = path.relative_to(config_root)
        if relative.as_posix() == "local_settings.json":
            continue
        if path.suffix.lower() in {".yaml", ".yml", ".json"}:
            files.append(path)
    return files


def _add_diagnostic_file(
    archive: zipfile.ZipFile,
    *,
    source: Path,
    archive_name: str,
    manifest: dict[str, Any],
    added: set[str],
) -> None:
    if archive_name in added:
        return
    size = source.stat().st_size
    if size > DIAGNOSTIC_MAX_FILE_BYTES:
        manifest["skipped"].append({"path": archive_name, "reason": "file_too_large", "size": size})
        return
    archive.write(source, arcname=archive_name)
    added.add(archive_name)
    manifest["files"].append({"path": archive_name, "source": str(source), "size": size})


def _base_project_id(project_id: str) -> str:
    for suffix in ("_trim", "_render", "_variant", "_ch2", "_preprocess", "_detect", "_coherence", "_poster"):
        if project_id.endswith(suffix):
            return project_id.removesuffix(suffix)
    return project_id


def _review_counts_from_manifest(
    project_dir: Path,
    review_manifest: dict[str, Any],
    *,
    recipe_ids: set[str] | None = None,
) -> dict[str, int]:
    recipes = [item for item in review_manifest.get("recipes", []) if isinstance(item, dict)]
    if recipe_ids is not None:
        recipes = [item for item in recipes if str(item.get("id", "")) in recipe_ids]
    if not recipes:
        return {}
    decisions = _load_review_decisions(project_dir)
    decision_items = decisions.get("items", {})
    if not isinstance(decision_items, dict):
        decision_items = {}
    counts = {status: 0 for status in ["needs_review", "auto_pass", "approved", "rejected"]}
    for recipe in recipes:
        recipe_id = str(recipe.get("id", ""))
        decision = decision_items.get(recipe_id, {})
        decision_status = decision.get("status") if isinstance(decision, dict) else None
        status = str(decision_status or recipe.get("review_status") or "auto_pass")
        counts[status] = counts.get(status, 0) + 1
    counts["total"] = len(recipes)
    return counts


def _review_sort_key(item: dict[str, Any]) -> tuple[int, float, str]:
    order = {"needs_review": 0, "auto_pass": 1, "approved": 2, "rejected": 3}
    status = str(item.get("review_status", "auto_pass"))
    clip = item.get("clip", {})
    clip_id = str(clip.get("id", "")) if isinstance(clip, dict) else ""
    return (order.get(status, 9), -float(item.get("priority_score", 0) or 0), clip_id)


def _get_recipe_for_clip(project_id: str, recipe_id: str, outputs_root: Path) -> ClipRecipe:
    manifest = get_review_manifest(project_id, outputs_root) or {}
    for item in manifest.get("recipes", []):
        if isinstance(item, dict) and str(item.get("id", "")) == recipe_id:
            return ClipRecipe(**item)
    raise ValueError("Clip recipe not found")


def _source_review_status(project_id: str, recipe_id: str, outputs_root: Path) -> str:
    manifest = get_review_manifest(project_id, outputs_root) or {}
    for item in manifest.get("recipes", []):
        if isinstance(item, dict) and str(item.get("id", "")) == recipe_id:
            return str(item.get("review_status") or "auto_pass")
    return "auto_pass"


def _episode_subtitle_dir(project_dir: Path) -> Path:
    direct = _first_existing(project_dir / "episode_subtitles", project_dir / "subtitles")
    if (direct / "ep01").exists() or list(direct.glob("ep*/ep*.json")):
        return direct
    for suffix in ("_trim", "_render", "_variant"):
        if project_dir.name.endswith(suffix):
            base = project_dir.name.removesuffix(suffix)
            sibling = project_dir.parent / f"{base}_ch2"
            if sibling.exists():
                return sibling
    return direct


def _collect_generated_srts(project_dir: Path) -> dict[int, Path]:
    subtitle_dir = _episode_subtitle_dir(project_dir)
    if not subtitle_dir.exists():
        return {}
    srts: dict[int, Path] = {}
    for path in sorted(subtitle_dir.glob("ep*/ep*.srt")):
        if is_sidecar_file(path):
            continue
        episode = episode_from_name(path.name) or episode_from_name(path.parent.name)
        if episode is not None:
            srts[episode] = path
    if not srts:
        for path in sorted(subtitle_dir.glob("*.srt")):
            if is_sidecar_file(path):
                continue
            episode = episode_from_name(path.name)
            if episode is not None:
                srts[episode] = path
    return srts


def _video_meta_path(project_dir: Path) -> Path:
    direct = _first_existing(
        project_dir / "preprocess" / "normalized" / "video_meta.json",
        project_dir / "normalized" / "video_meta.json",
    )
    if direct.exists():
        return direct
    for suffix in ("_trim", "_render", "_variant"):
        if project_dir.name.endswith(suffix):
            base = project_dir.name.removesuffix(suffix)
            sibling = project_dir.parent / f"{base}_preprocess" / "normalized" / "video_meta.json"
            if sibling.exists():
                return sibling
    return direct


def _hook_candidates_path(project_dir: Path) -> Path:
    return _stage_artifact_path(project_dir, stage_name="detect", filename="hook_candidates.json")


def _breakpoint_candidates_path(project_dir: Path) -> Path:
    return _stage_artifact_path(project_dir, stage_name="detect", filename="breakpoint_candidates.json")


def _coherence_checks_path(project_dir: Path) -> Path:
    return _stage_artifact_path(project_dir, stage_name="coherence", filename="coherence_checks.json")


def _stage_artifact_path(project_dir: Path, *, stage_name: str, filename: str) -> Path:
    direct = _first_existing(project_dir / stage_name / filename, project_dir / filename)
    if direct.exists():
        return direct
    for suffix in ("_trim", "_render", "_variant", "_detect", "_coherence"):
        if project_dir.name.endswith(suffix):
            base = project_dir.name.removesuffix(suffix)
            sibling = project_dir.parent / f"{base}_{stage_name}" / filename
            if sibling.exists():
                return sibling
    return direct


def _load_video_meta(path: Path) -> list[VideoMeta]:
    data = _read_json(path)
    if not isinstance(data, list):
        raise ValueError("Invalid video metadata")
    return [VideoMeta(**item) for item in data]


def _adjust_recipe(
    recipe: ClipRecipe,
    video_meta: dict[int, VideoMeta],
    *,
    start_offset_ms: int,
    end_offset_ms: int,
) -> ClipRecipe:
    segments = [segment.model_copy() for segment in recipe.segments]
    if not segments:
        raise ValueError("Clip recipe has no segments")
    first = segments[0]
    last = segments[-1]
    if len(segments) == 1:
        duration_limit = video_meta.get(first.episode).duration_ms if video_meta.get(first.episode) else first.end_ms
        start_ms = max(0, first.start_ms + start_offset_ms)
        end_ms = min(duration_limit, first.end_ms + end_offset_ms)
        if end_ms - start_ms < 1000:
            raise ValueError("Adjustment leaves clip shorter than 1 second")
        segments[0] = ClipSegment(episode=first.episode, start_ms=start_ms, end_ms=end_ms)
    else:
        first_start_ms = max(0, min(first.start_ms + start_offset_ms, first.end_ms - 1000))
        last_duration_limit = video_meta.get(last.episode).duration_ms if video_meta.get(last.episode) else last.end_ms
        last_end_ms = min(last_duration_limit, max(last.start_ms + 1000, last.end_ms + end_offset_ms))
        segments[0] = ClipSegment(episode=first.episode, start_ms=first_start_ms, end_ms=first.end_ms)
        segments[-1] = ClipSegment(episode=last.episode, start_ms=last.start_ms, end_ms=last_end_ms)
    total_duration_ms = sum(segment.end_ms - segment.start_ms for segment in segments)
    if total_duration_ms < 1000:
        raise ValueError("Adjustment leaves clip shorter than 1 second")
    return recipe.model_copy(update={"segments": segments, "total_duration_ms": total_duration_ms})


def _project_minimum_clip_duration_ms(project_dir: Path) -> int:
    manifest_path = _review_manifest_path(project_dir)
    if not manifest_path.exists():
        return 0
    manifest = _read_json(manifest_path)
    quality = manifest.get("quality", {}) if isinstance(manifest, dict) else {}
    if not isinstance(quality, dict):
        return 0
    try:
        return max(0, int(round(float(quality.get("min_clip_duration_sec", 0) or 0) * 1000)))
    except (TypeError, ValueError):
        return 0


def _replace_render_manifest_record(project_dir: Path, record: dict[str, Any]) -> None:
    manifest_path = _first_existing(project_dir / "render_manifest.json", project_dir / "render" / "render_manifest.json")
    records: list[dict[str, Any]] = []
    if manifest_path.exists():
        data = _read_json(manifest_path)
        if isinstance(data, list):
            records = [item for item in data if isinstance(item, dict)]
    replaced = False
    for index, item in enumerate(records):
        if str(item.get("recipe_id", "")) == str(record.get("recipe_id", "")):
            records[index] = record
            replaced = True
            break
    if not replaced:
        records.append(record)
    _write_json(manifest_path, records)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", value.strip().lower())
    slug = re.sub(r"_+", "_", slug).strip("_-")
    return slug or "drama"


def _unique_project_id(project_id: str, *, outputs_root: Path, input_root: Path) -> str:
    candidate = project_id
    counter = 2
    while (outputs_root / candidate).exists() or (input_root / candidate).exists():
        candidate = f"{project_id}_{counter}"
        counter += 1
    return candidate


def _safe_filename(filename: str) -> str:
    name = Path(filename).name
    safe = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip()
    if not safe or safe in {".", ".."}:
        raise ValueError("Invalid upload filename")
    return safe


def _safe_artifact_id(value: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    return safe or "clip"


def _unique_strings(values: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _preview_command(*, ffmpeg_path: str, source_path: Path, output_path: Path) -> list[str]:
    return [
        ffmpeg_path,
        "-y",
        "-i",
        str(source_path),
        "-vf",
        "scale='if(gt(iw,ih),-2,360)':'if(gt(iw,ih),360,-2)'",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "28",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def _run_preview_command(
    command: list[str],
    *,
    timeout_sec: float = 900.0,
    termination_grace_sec: float = 10.0,
    source_path: Path | None = None,
    output_path: Path | None = None,
) -> None:
    run_ffmpeg(
        command,
        timeout_sec=timeout_sec,
        termination_grace_sec=termination_grace_sec,
        operation="clip_preview",
        source_path=source_path,
        output_path=output_path,
    )


def _first_existing(*paths: Path) -> Path:
    for path in paths:
        if path.exists():
            return path
    return paths[0]


def _review_manifest_path(project_dir: Path) -> Path:
    direct = _first_existing(project_dir / "review_manifest.json", project_dir / "variant" / "review_manifest.json")
    if direct.exists():
        return direct
    for suffix in ("_trim", "_render"):
        if project_dir.name.endswith(suffix):
            sibling = project_dir.parent / f"{project_dir.name.removesuffix(suffix)}_variant" / "review_manifest.json"
            if sibling.exists():
                return sibling
    return direct
