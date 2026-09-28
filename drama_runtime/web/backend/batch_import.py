from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from slicer.episode_discovery import episode_from_name
from slicer.models import EpisodeSubtitle
from slicer.subtitle_gen.srt_utils import parse_srt
from slicer.atomic_io import atomic_write_json
from web.backend.services import (
    acquire_project_task_lock,
    create_project,
    finish_project_task_record,
    list_projects,
    project_task_slot,
    release_project_task_lock,
    utc_now,
)
from web.backend.tasks import TaskPaused, run_subtitle_job, _episode_subtitle_complete


FEISHU_APP_TOKEN = os.getenv("FEISHU_BITABLE_APP_TOKEN", "WMJLbuODcaI1i8sz2ABcgrVAnKd")
FEISHU_TABLE_ID = os.getenv("FEISHU_BITABLE_TABLE_ID", "tblC3rVfRM2eYIhr")
FEISHU_VIEW_ID = os.getenv("FEISHU_BITABLE_VIEW_ID", "vewGyMTIGj")
FEISHU_DRAMA_ID_FIELD = os.getenv("FEISHU_BITABLE_DRAMA_ID_FIELD", "minis ID@刘芷君")
ALLOWED_SMB_HOSTS = {
    value.strip()
    for value in os.getenv(
        "BATCH_IMPORT_ALLOWED_SMB_HOSTS",
        "172.16.43.6,172.16.30.10,172.16.31.138,172.16.30.125",
    ).split(",")
    if value.strip()
}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
_JOB_LOCK = threading.Lock()
_IMPORT_LOCK = threading.Lock()
_MATERIAL_INDEX_LOCK = threading.Lock()
_MATERIAL_INDEX_CACHE: dict[str, tuple[float, list[Path]]] = {}
_MATERIAL_INDEX_TTL_SECONDS = 300


class BatchImportError(RuntimeError):
    pass


def parse_drama_ids(values: list[str] | str) -> list[str]:
    raw = values if isinstance(values, str) else "\n".join(str(item) for item in values)
    result: list[str] = []
    seen: set[str] = set()
    for value in re.split(r"[\s,，;；]+", raw):
        clean = value.strip()
        if not clean or clean in seen:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", clean):
            raise ValueError(f"Invalid drama ID: {clean}")
        seen.add(clean)
        result.append(clean)
    if not result:
        raise ValueError("At least one drama ID is required")
    if len(result) > 100:
        raise ValueError("At most 100 drama IDs can be imported at once")
    return result


class FeishuBitableClient:
    def __init__(self, app_id: str, app_secret: str) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self._token: str | None = None
        self._token_lock = threading.Lock()

    @classmethod
    def from_environment(cls, env_file: Path = Path(".env.local")) -> "FeishuBitableClient":
        values = _read_env_file(env_file)
        stored_app_id, stored_app_secret = _stored_feishu_credentials()
        app_id = (
            os.getenv("DRAMA_FEISHU_APP_ID")
            or values.get("DRAMA_FEISHU_APP_ID", "")
            or stored_app_id
            or os.getenv("FEISHU_APP_ID")
            or values.get("FEISHU_APP_ID", "")
        )
        app_secret = (
            os.getenv("DRAMA_FEISHU_APP_SECRET")
            or values.get("DRAMA_FEISHU_APP_SECRET", "")
            or stored_app_secret
            or os.getenv("FEISHU_APP_SECRET")
            or values.get("FEISHU_APP_SECRET", "")
        )
        if not _valid_feishu_app_id(app_id) or not _valid_feishu_app_secret(app_secret):
            raise BatchImportError(
                "飞书应用凭据未配置、仍为占位符或格式无效。"
                "请在 EVA「工具 → 工具配置」中填写真实的飞书 App ID 和 App Secret。"
            )
        return cls(app_id.strip(), app_secret.strip())

    def find_drama(self, drama_id: str) -> dict[str, Any] | None:
        payload = {
            "view_id": FEISHU_VIEW_ID,
            "field_names": [FEISHU_DRAMA_ID_FIELD, "资产code", "自用剧名", "中文剧名（新）", "资源地址", "总集数", "语种"],
            "filter": {
                "conjunction": "and",
                "conditions": [{"field_name": FEISHU_DRAMA_ID_FIELD, "operator": "is", "value": [drama_id]}],
            },
            "automatic_fields": False,
            "page_size": 20,
        }
        data = self._call(
            f"https://open.feishu.cn/open-apis/bitable/v1/apps/{FEISHU_APP_TOKEN}/tables/{FEISHU_TABLE_ID}/records/search",
            method="POST",
            payload=payload,
        )
        items = (data.get("data") or {}).get("items") or []
        if not items:
            return None
        if len(items) != 1:
            raise BatchImportError(f"drama_id {drama_id} matched {len(items)} records")
        fields = items[0].get("fields") or {}
        return {
            "record_id": items[0].get("record_id"),
            "drama_id": _field_text(fields.get(FEISHU_DRAMA_ID_FIELD)) or drama_id,
            "asset_code": _field_text(fields.get("资产code")),
            "drama_name": _field_text(fields.get("自用剧名")) or _field_text(fields.get("中文剧名（新）")),
            "resource_address": _field_text(fields.get("资源地址")),
            "episode_count": _field_int(fields.get("总集数")),
            "language": _field_text(fields.get("语种")),
        }

    def _call(self, url: str, *, method: str = "GET", payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._token is None:
            with self._token_lock:
                if self._token is None:
                    self._token = self._tenant_token()
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            url,
            data=body,
            method=method,
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json; charset=utf-8"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                data = json.loads(exc.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                data = {}
            if data.get("code") == 91403:
                raise BatchImportError(
                    "当前飞书应用无权访问短剧多维表（错误码 91403）。"
                    "请确认该应用已加入目标多维表的协作成员，并开通多维表格记录读取权限。"
                ) from exc
            if data.get("code") is not None:
                raise BatchImportError(f"Feishu API error {data.get('code')}: {data.get('msg')}") from exc
            raise BatchImportError(f"Feishu request failed: HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise BatchImportError(f"Feishu request failed: {exc}") from exc
        if data.get("code") != 0:
            raise BatchImportError(f"Feishu API error {data.get('code')}: {data.get('msg')}")
        return data

    def _tenant_token(self) -> str:
        request = urllib.request.Request(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            data=json.dumps({"app_id": self.app_id, "app_secret": self.app_secret}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError) as exc:
            raise BatchImportError(f"Feishu authentication failed: {exc}") from exc
        token = data.get("tenant_access_token")
        if data.get("code") != 0 or not token:
            if data.get("code") == 10003:
                raise BatchImportError(
                    "飞书应用凭据无效（错误码 10003）。"
                    "请在 EVA「工具 → 工具配置」中更新飞书 App ID / App Secret，"
                    "并确认两者来自同一个飞书企业自建应用。"
                )
            raise BatchImportError(f"Feishu authentication error {data.get('code')}: {data.get('msg')}")
        return str(token)


def preview_batch_import(
    drama_ids: list[str] | str,
    *,
    outputs_root: Path = Path("outputs"),
    client: FeishuBitableClient | None = None,
    volume_root: Path = Path("/Volumes"),
    episode_count_overrides: list[str] | None = None,
) -> dict[str, Any]:
    ids = parse_drama_ids(drama_ids)
    override_ids = set(episode_count_overrides or [])
    if not override_ids.issubset(set(ids)):
        raise ValueError("集数覆盖项必须包含在本次检查的剧目 ID 中")
    client = client or FeishuBitableClient.from_environment()
    existing = {str(item.get("drama_id") or "").strip(): item for item in list_projects(outputs_root)}
    records: dict[str, dict[str, Any] | None | Exception] = {}
    with ThreadPoolExecutor(max_workers=min(6, len(ids)), thread_name_prefix="feishu-lookup") as executor:
        futures = {executor.submit(client.find_drama, drama_id): drama_id for drama_id in ids}
        for future in as_completed(futures):
            drama_id = futures[future]
            try:
                records[drama_id] = future.result()
            except Exception as exc:
                records[drama_id] = exc
    items = []
    for drama_id in ids:
        try:
            record = records[drama_id]
            if isinstance(record, Exception):
                raise record
            if record is None:
                raise BatchImportError("No matching Feishu record")
            if not record["asset_code"] or not record["drama_name"] or not record["resource_address"]:
                raise BatchImportError("Feishu record is missing asset code, drama name, or resource address")
            if _is_baidu_share_link(record["resource_address"]):
                resource_dir = resolve_baidu_material_dir(record["asset_code"], volume_root=volume_root)
                source_dir = resolve_episode_video_dir(resource_dir)
            else:
                source_dir = resolve_positive_film_dir(record["resource_address"], volume_root=volume_root)
                resource_dir = source_dir.parent
            videos = discover_episode_videos(source_dir)
            expected = record.get("episode_count")
            subtitles, subtitle_note = discover_complete_subtitle_set(resource_dir, [episode for episode, _ in videos])
            duplicate = existing.get(drama_id)
            count_mismatch = bool(expected and len(videos) != expected)
            count_overridden = count_mismatch and drama_id in override_ids
            if duplicate:
                status = "duplicate"
            elif count_mismatch and not count_overridden:
                status = "episode_count_mismatch"
            else:
                status = "ready"
            item = {
                **record,
                "project_name": f"{record['drama_id']}-{record['drama_name']}-{record['asset_code']}",
                "resource_dir": str(resource_dir),
                "source_dir": str(source_dir),
                "video_count": len(videos),
                "feishu_episode_count": expected,
                "episode_count_overridden": count_overridden,
                "subtitle_mode": "import" if subtitles else "generate",
                "subtitle_count": len(subtitles),
                "subtitle_note": subtitle_note,
                "status": status,
                "existing_project_id": duplicate.get("id") if duplicate else None,
            }
            if count_mismatch:
                item["count_mismatch_note"] = (
                    f"飞书记录为 {expected} 集，网盘“正片”实际为 {len(videos)} 集"
                )
        except Exception as exc:
            item = {"drama_id": drama_id, "status": "error", "error": str(exc)}
        items.append(item)
    return {
        "items": items,
        "summary": {
            "total": len(items),
            "ready": sum(item["status"] == "ready" for item in items),
            "duplicate": sum(item["status"] == "duplicate" for item in items),
            "error": sum(item["status"] in {"error", "episode_count_mismatch"} for item in items),
        },
    }


def resolve_positive_film_dir(resource_address: str, *, volume_root: Path = Path("/Volumes")) -> Path:
    resource_dir = resolve_resource_dir(resource_address, volume_root=volume_root)
    target = resource_dir / "正片"
    if not target.is_dir():
        raise BatchImportError("正片 directory was not found")
    return target


def resolve_baidu_material_dir(asset_code: str, *, volume_root: Path = Path("/Volumes")) -> Path:
    root = _baidu_material_root(volume_root)
    needle = asset_code.strip().casefold()
    if not needle:
        raise BatchImportError("飞书记录缺少资产 Code")
    candidates = _get_baidu_material_index(root)
    unique = sorted({path for path in candidates if needle in path.name.casefold()})
    if not unique:
        raise BatchImportError(f"发行部共享盘暂未上传该资产：{asset_code}，请稍后刷新共享盘索引重试")
    if len(unique) > 1:
        names = "、".join(path.name for path in unique[:5])
        raise BatchImportError(f"资产 Code 匹配到多个目录，请人工确认：{names}")
    return unique[0]


def refresh_baidu_material_index(*, volume_root: Path = Path("/Volumes")) -> dict[str, Any]:
    root = _baidu_material_root(volume_root)
    candidates = _get_baidu_material_index(root, force=True)
    return {"root": str(root), "directory_count": len(candidates), "refreshed": True}


def _baidu_material_root(volume_root: Path) -> Path:
    configured = os.getenv("BATCH_IMPORT_BAIDU_MATERIAL_ROOT", "").strip()
    root = Path(configured).expanduser() if configured and volume_root == Path("/Volumes") else volume_root / "海外发行" / "百度网盘物料"
    if not root.is_dir():
        raise BatchImportError("百度网盘物料共享目录尚未连接")
    return root


def _get_baidu_material_index(root: Path, *, force: bool = False) -> list[Path]:
    key = str(root)
    now = time.monotonic()
    with _MATERIAL_INDEX_LOCK:
        cached = _MATERIAL_INDEX_CACHE.get(key)
        if not force and cached and now - cached[0] < _MATERIAL_INDEX_TTL_SECONDS:
            return list(cached[1])
        directories: list[Path] = []
        top_level = _list_child_directories(root)
        directories.extend(top_level)
        # Asset projects are either directly under the root or one category/month folder below it.
        # Never descend into an asset project's 成片/正片/media folders over SMB.
        for parent in top_level:
            directories.extend(_list_child_directories(parent))
        unique = list({str(path): path for path in directories}.values())
        _MATERIAL_INDEX_CACHE[key] = (now, unique)
        return list(unique)


def _list_child_directories(parent: Path) -> list[Path]:
    try:
        return [path for path in parent.iterdir() if path.is_dir() and not path.name.startswith(".")]
    except OSError:
        return []


def resolve_episode_video_dir(resource_dir: Path) -> Path:
    for name in ("正片", "成片"):
        candidate = resource_dir / name
        if candidate.is_dir():
            return candidate
    if any(
        path.is_file() and not path.name.startswith(".") and path.suffix.lower() in VIDEO_EXTENSIONS
        for path in resource_dir.iterdir()
    ):
        return resource_dir
    raise BatchImportError("资产目录中没有找到“正片”“成片”或剧集视频")


def _is_baidu_share_link(value: str) -> bool:
    return bool(re.search(r"https?://(?:pan\.)?baidu\.com/", value.strip(), flags=re.IGNORECASE))


def resolve_resource_dir(resource_address: str, *, volume_root: Path = Path("/Volumes")) -> Path:
    raw = resource_address.strip().replace("/", "\\")
    if not raw.startswith("\\\\"):
        raise BatchImportError("Resource address must be an SMB UNC path")
    parts = [part for part in raw.lstrip("\\").split("\\") if part]
    if len(parts) < 3:
        raise BatchImportError("Resource address is incomplete")
    host = parts[0]
    share = parts[1]
    relative = list(parts[2:])
    if host not in ALLOWED_SMB_HOSTS:
        raise BatchImportError(f"SMB host is not allowed: {host}")
    if any(part in {"", ".", ".."} for part in [share, *relative]):
        raise BatchImportError("Resource address contains an unsafe path component")
    root = volume_root / share
    if not root.is_dir():
        raise BatchImportError(f"SMB share is not mounted: {share} ({host})")
    target = root.joinpath(*relative)
    if not target.is_dir():
        raise BatchImportError("Resource directory was not found")
    return target


def discover_episode_videos(source_dir: Path) -> list[tuple[int, Path]]:
    by_episode: dict[int, Path] = {}
    for path in source_dir.iterdir():
        if not path.is_file() or path.name.startswith("._") or path.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        episode = episode_from_name(path.name)
        if episode is None:
            continue
        if episode in by_episode:
            raise BatchImportError(f"Duplicate video for episode {episode}")
        by_episode[episode] = path
    if not by_episode:
        raise BatchImportError("No episode videos found in 正片")
    episodes = sorted(by_episode)
    expected = list(range(1, episodes[-1] + 1))
    if episodes != expected:
        missing = sorted(set(expected) - set(episodes))
        raise BatchImportError(f"Episode sequence is incomplete; missing: {missing[:10]}")
    return [(episode, by_episode[episode]) for episode in episodes]


def discover_complete_subtitle_set(resource_dir: Path, episodes: list[int]) -> tuple[list[tuple[int, Path]], str]:
    subtitles, invalid = _discover_valid_subtitle_files(resource_dir, episodes)
    if not subtitles:
        return [], "未找到 SRT，将自动生成字幕"
    expected = set(episodes)
    if {episode for episode, _path in subtitles} != expected:
        missing = sorted(expected - {episode for episode, _path in subtitles})
        note = f"字幕不完整，将保留有效字幕并自动补齐；有效 {len(subtitles)}/{len(expected)}"
        if missing:
            note += f"，缺少 {missing[:10]}"
        if invalid:
            note += f"，无效文件 {len(invalid)} 个"
        return [], note
    return subtitles, f"发现完整有效字幕 {len(expected)} 集"


def _discover_valid_subtitle_files(resource_dir: Path, episodes: list[int]) -> tuple[list[tuple[int, Path]], list[str]]:
    expected = set(episodes)
    candidates: list[Path] = [
        path for path in resource_dir.iterdir()
        if path.is_file() and path.suffix.lower() == ".srt" and not path.name.startswith("._")
    ]
    for directory in resource_dir.iterdir():
        if directory.is_dir() and "字幕" in directory.name:
            candidates.extend(
                path for path in directory.rglob("*")
                if path.is_file() and path.suffix.lower() == ".srt" and not path.name.startswith("._")
            )
    by_episode: dict[int, Path] = {}
    invalid: list[str] = []
    for path in sorted(candidates):
        episode = episode_from_name(path.name)
        if episode is None or episode not in expected:
            invalid.append(path.name)
            continue
        try:
            if path.stat().st_size <= 0 or not parse_srt(path):
                invalid.append(path.name)
                continue
        except Exception:
            invalid.append(path.name)
            continue
        if episode in by_episode:
            invalid.append(path.name)
            continue
        by_episode[episode] = path
    return [(episode, by_episode[episode]) for episode in sorted(by_episode)], invalid


def create_batch_job(preview: dict[str, Any], *, outputs_root: Path = Path("outputs"), created_by: str | None = None) -> dict[str, Any]:
    ready = [item for item in preview.get("items", []) if item.get("status") == "ready"]
    if not ready:
        raise ValueError("No projects are ready to import")
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id,
        "status": "pending",
        "created_at": utc_now(),
        "created_by": created_by,
        "progress": 0,
        "items": ready,
        "results": [],
    }
    _write_job(outputs_root, job)
    return job


def run_batch_job(
    job_id: str,
    *,
    outputs_root: Path = Path("outputs"),
    input_root: Path = Path("data/input"),
) -> None:
    with _IMPORT_LOCK:
        _run_batch_job(job_id, outputs_root=outputs_root, input_root=input_root)


def start_batch_job(
    job_id: str,
    *,
    outputs_root: Path = Path("outputs"),
    input_root: Path = Path("data/input"),
) -> threading.Thread:
    worker = threading.Thread(
        target=run_batch_job,
        kwargs={"job_id": job_id, "outputs_root": outputs_root, "input_root": input_root},
        name=f"batch-import-{job_id[:8]}",
        daemon=True,
    )
    worker.start()
    return worker


@contextmanager
def _batch_project_task(*, project_id: str, outputs_root: Path):
    """Run one batch mutation under the same lock and slot as API tasks."""
    lock = acquire_project_task_lock(project_id=project_id, stage="batch_import", outputs_root=outputs_root)
    status = "completed"
    error: str | None = None
    try:
        with project_task_slot():
            yield lock
    except TaskPaused as exc:
        status = "paused"
        error = str(exc)
        raise
    except Exception as exc:
        status = "failed"
        error = str(exc)
        raise
    finally:
        try:
            finish_project_task_record(
                project_id=project_id,
                task_id=str(lock["task_id"]),
                status=status,
                error=error,
                outputs_root=outputs_root,
            )
        finally:
            release_project_task_lock(
                project_id=project_id,
                task_id=str(lock["task_id"]),
                outputs_root=outputs_root,
            )


def _run_batch_job(
    job_id: str,
    *,
    outputs_root: Path,
    input_root: Path,
) -> None:
    job = get_batch_job(job_id, outputs_root=outputs_root)
    job["status"] = "running"
    job["phase"] = "creating_projects"
    _write_job(outputs_root, job)
    total = len(job["items"])
    # Create every project first so all rows become visible immediately.
    for index, item in enumerate(job["items"], start=1):
        result: dict[str, Any] = {"drama_id": item["drama_id"], "project_name": item["project_name"], "status": "creating_project"}
        job["current_drama_id"] = item["drama_id"]
        job["results"].append(result)
        _write_job(outputs_root, job)
        try:
            existing = next((project for project in list_projects(outputs_root) if str(project.get("drama_id")) == item["drama_id"]), None)
            if existing:
                result.update({"status": "duplicate", "project_id": existing["id"]})
            else:
                project = create_project(
                    name=item["project_name"],
                    drama_id=item["drama_id"],
                    drama_name=item["drama_name"],
                    asset_code=item["asset_code"],
                    created_by=job.get("created_by"),
                    outputs_root=outputs_root,
                    input_root=input_root,
                )
                result.update({"status": "project_created", "project_id": project["id"], "input_dir": project["input_dir"]})
        except Exception as exc:
            result.update({"status": "failed", "error": str(exc)})
        job["progress"] = round(index / total * 10)
        _write_job(outputs_root, job)

    # Import resources and then resolve subtitles project by project.
    for index, (item, result) in enumerate(zip(job["items"], job["results"]), start=1):
        if result["status"] in {"failed", "duplicate"}:
            continue
        job["phase"] = "importing_resources"
        job["current_drama_id"] = item["drama_id"]
        result["status"] = "importing_resources"
        _write_job(outputs_root, job)
        try:
            with _batch_project_task(project_id=str(result["project_id"]), outputs_root=outputs_root) as lock:
                videos = discover_episode_videos(Path(item["source_dir"]))
                _copy_episode_videos(
                    videos,
                    Path(result["input_dir"]),
                    progress=lambda done, idx=index: _update_copy_progress(job, outputs_root, idx, total, done, len(videos)),
                )
                result["video_count"] = len(videos)
                resource_dir = Path(item["resource_dir"])
                subtitles, note = discover_complete_subtitle_set(resource_dir, [episode for episode, _ in videos])
                result["subtitle_note"] = note
                if subtitles:
                    job["phase"] = "importing_subtitles"
                    result["status"] = "importing_subtitles"
                    _write_job(outputs_root, job)
                    _copy_subtitles(subtitles, Path(result["input_dir"]))
                    result.update({"status": "completed", "subtitle_status": "imported", "subtitle_count": len(subtitles)})
                else:
                    job["phase"] = "generating_subtitles"
                    result["status"] = "generating_subtitles"
                    _write_job(outputs_root, job)
                    partial_subtitles, _invalid = _discover_valid_subtitle_files(
                        resource_dir,
                        [episode for episode, _path in videos],
                    )
                    if partial_subtitles:
                        _copy_subtitles(partial_subtitles, Path(result["input_dir"]))
                    run_subtitle_job(
                        project_id=result["project_id"],
                        input_root=input_root,
                        outputs_root=outputs_root,
                        task_id=str(lock["task_id"]),
                    )
                    result.update(
                        {
                            "status": "completed",
                            "subtitle_status": "generated",
                            "subtitle_count": len(videos),
                            "uploaded_subtitle_count": len(partial_subtitles),
                        }
                    )
        except Exception as exc:
            result.update({"status": "failed", "error": str(exc)})
        job["progress"] = 10 + round(index / total * 80)
        _write_job(outputs_root, job)

    # Fast final reconciliation: compare episode numbers and file sizes rather
    # than checksumming multi-gigabyte media over SMB.  Only missing or changed
    # files are copied again, and subtitle generation resumes only incomplete
    # episodes because run_subtitle_job skips complete episode artifacts.
    job["phase"] = "validating"
    job.pop("copy_progress", None)
    for index, (item, result) in enumerate(zip(job["items"], job["results"]), start=1):
        if result.get("status") == "duplicate" or not result.get("project_id"):
            continue
        job["current_drama_id"] = item["drama_id"]
        result["status"] = "validating"
        _write_job(outputs_root, job)
        try:
            with _batch_project_task(project_id=str(result["project_id"]), outputs_root=outputs_root) as lock:
                validation = _reconcile_batch_item(
                    item=item,
                    result=result,
                    outputs_root=outputs_root,
                    input_root=input_root,
                    task_id=str(lock["task_id"]),
                )
            result.update(validation)
            result.pop("error", None)
            result["status"] = "completed"
        except Exception as exc:
            result.update({"status": "failed", "validation_status": "failed", "error": str(exc)})
        job["progress"] = 90 + round(index / total * 10)
        _write_job(outputs_root, job)
    job.pop("current_drama_id", None)
    job["status"] = "completed" if all(item["status"] in {"completed", "duplicate"} for item in job["results"]) else "completed_with_errors"
    job["finished_at"] = utc_now()
    _write_job(outputs_root, job)


def get_batch_job(job_id: str, *, outputs_root: Path = Path("outputs")) -> dict[str, Any]:
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise FileNotFoundError(job_id)
    path = _job_path(outputs_root, job_id)
    if not path.is_file():
        raise FileNotFoundError(job_id)
    return json.loads(path.read_text(encoding="utf-8"))


def _copy_episode_videos(videos: list[tuple[int, Path]], destination: Path, *, progress: Callable[[int], None]) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for done, (episode, source) in enumerate(videos, start=1):
        target = destination / f"{episode}{source.suffix.lower()}"
        temporary = target.with_name(target.name + ".part")
        try:
            with source.open("rb") as src, temporary.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=8 * 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            if temporary.stat().st_size != source.stat().st_size:
                raise BatchImportError(f"Size verification failed for episode {episode}")
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()
        progress(done)


def _copy_subtitles(subtitles: list[tuple[int, Path]], destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for episode, source in subtitles:
        target = destination / f"{episode}.srt"
        temporary = target.with_name(target.name + ".part")
        try:
            shutil.copy2(source, temporary)
            if temporary.stat().st_size <= 0 or not parse_srt(temporary):
                raise BatchImportError(f"Subtitle verification failed for episode {episode}")
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()


def _reconcile_batch_item(
    *,
    item: dict[str, Any],
    result: dict[str, Any],
    outputs_root: Path,
    input_root: Path,
    task_id: str | None = None,
) -> dict[str, Any]:
    source_dir = Path(str(item["source_dir"]))
    resource_dir = Path(str(item["resource_dir"]))
    project_id = str(result["project_id"])
    input_dir = input_root / project_id
    videos = discover_episode_videos(source_dir)
    episodes = [episode for episode, _path in videos]

    missing_videos = _video_files_needing_copy(videos, input_dir)
    if missing_videos:
        _copy_episode_videos(missing_videos, input_dir, progress=lambda _done: None)
    remaining_videos = _video_files_needing_copy(videos, input_dir)
    if remaining_videos:
        raise BatchImportError(f"Resource validation failed; video episodes still missing: {[ep for ep, _ in remaining_videos][:10]}")

    source_subtitles, subtitle_note = discover_complete_subtitle_set(resource_dir, episodes)
    repaired_subtitles: list[int] = []
    if source_subtitles:
        missing_subtitles = _subtitle_files_needing_copy(source_subtitles, input_dir)
        if missing_subtitles:
            _copy_subtitles(missing_subtitles, input_dir)
            repaired_subtitles = [episode for episode, _path in missing_subtitles]
        remaining_subtitles = _subtitle_files_needing_copy(source_subtitles, input_dir)
        if remaining_subtitles:
            raise BatchImportError(
                f"Subtitle validation failed; uploaded episodes still missing: {[ep for ep, _ in remaining_subtitles][:10]}"
            )
        subtitle_status = "imported"
        subtitle_count = len(source_subtitles)
    else:
        subtitle_dir = outputs_root / project_id / "episode_subtitles"
        missing_generated = _missing_generated_subtitles(subtitle_dir, episodes)
        if missing_generated:
            _mark_invalid_generated_subtitles_for_retry(subtitle_dir, missing_generated)
            run_subtitle_job(
                project_id=project_id,
                input_root=input_root,
                outputs_root=outputs_root,
                task_id=task_id,
            )
            repaired_subtitles = missing_generated
        remaining_generated = _missing_generated_subtitles(subtitle_dir, episodes)
        if remaining_generated:
            raise BatchImportError(f"Subtitle validation failed; generated episodes still missing: {remaining_generated[:10]}")
        subtitle_status = "generated"
        subtitle_count = len(episodes)

    return {
        "video_count": len(videos),
        "subtitle_count": subtitle_count,
        "subtitle_status": subtitle_status,
        "subtitle_note": subtitle_note,
        "validation_status": "repaired" if missing_videos or repaired_subtitles else "passed",
        "validation": {
            "expected_videos": len(videos),
            "verified_videos": len(videos),
            "repaired_video_episodes": [episode for episode, _path in missing_videos],
            "expected_subtitles": len(episodes),
            "verified_subtitles": subtitle_count,
            "repaired_subtitle_episodes": repaired_subtitles,
        },
    }


def _video_files_needing_copy(videos: list[tuple[int, Path]], destination: Path) -> list[tuple[int, Path]]:
    missing: list[tuple[int, Path]] = []
    for episode, source in videos:
        target = destination / f"{episode}{source.suffix.lower()}"
        try:
            matches = target.is_file() and target.stat().st_size == source.stat().st_size and target.stat().st_size > 0
        except OSError:
            matches = False
        if not matches:
            missing.append((episode, source))
    return missing


def _subtitle_files_needing_copy(subtitles: list[tuple[int, Path]], destination: Path) -> list[tuple[int, Path]]:
    missing: list[tuple[int, Path]] = []
    for episode, source in subtitles:
        target = destination / f"{episode}.srt"
        try:
            matches = (
                target.is_file()
                and target.stat().st_size == source.stat().st_size
                and target.stat().st_size > 0
                and bool(parse_srt(target))
            )
        except (OSError, ValueError, UnicodeError):
            matches = False
        if not matches:
            missing.append((episode, source))
    return missing


def _missing_generated_subtitles(subtitle_dir: Path, episodes: list[int]) -> list[int]:
    missing: list[int] = []
    for episode in episodes:
        ep_name = f"ep{episode:02d}"
        episode_dir = subtitle_dir / ep_name
        srt_path = episode_dir / f"{ep_name}.srt"
        json_path = episode_dir / f"{ep_name}.json"
        try:
            payload = EpisodeSubtitle.model_validate_json(json_path.read_text(encoding="utf-8"))
            complete = (
                srt_path.is_file()
                and srt_path.stat().st_size > 0
                and bool(parse_srt(srt_path))
                and payload.episode == episode
                and not payload.subtitle_missing
                and _episode_subtitle_complete(subtitle_dir, episode)
            )
        except (OSError, ValueError, UnicodeError):
            complete = False
        if not complete:
            missing.append(episode)
    return missing


def _mark_invalid_generated_subtitles_for_retry(subtitle_dir: Path, episodes: list[int]) -> None:
    for episode in episodes:
        ep_name = f"ep{episode:02d}"
        srt_path = subtitle_dir / ep_name / f"{ep_name}.srt"
        if not srt_path.is_file():
            continue
        try:
            valid = srt_path.stat().st_size > 0 and bool(parse_srt(srt_path))
        except (OSError, ValueError, UnicodeError):
            valid = False
        if valid:
            continue
        backup = srt_path.with_suffix(".srt.invalid")
        if backup.exists():
            backup = srt_path.with_name(f"{srt_path.name}.{int(time.time())}.invalid")
        os.replace(srt_path, backup)


def _update_copy_progress(job: dict[str, Any], outputs_root: Path, project_index: int, total_projects: int, done: int, total_files: int) -> None:
    job["progress"] = 10 + round(((project_index - 1) + done / max(1, total_files)) / total_projects * 70)
    job["copy_progress"] = {"completed": done, "total": total_files}
    _write_job(outputs_root, job)


def _job_path(outputs_root: Path, job_id: str) -> Path:
    return outputs_root / ".batch_import_jobs" / f"{job_id}.json"


def _write_job(outputs_root: Path, job: dict[str, Any]) -> None:
    path = _job_path(outputs_root, str(job["id"]))
    with _JOB_LOCK:
        atomic_write_json(path, job)


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        clean = line.strip()
        if not clean or clean.startswith("#") or "=" not in clean:
            continue
        key, value = clean.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def _stored_feishu_credentials() -> tuple[str, str]:
    """Return EVA's shared Feishu credentials, with a legacy-safe fallback.

    During migration the legacy drama credential was retained in
    ``na_settings`` while ``td_settings`` may hold a different Feishu app for
    the generic data-scraping tool. Prefer the migrated credential because it
    is the application already authorized for the drama Bitable. A dedicated
    ``DRAMA_FEISHU_*`` environment pair still takes precedence in
    :meth:`FeishuBitableClient.from_environment`.
    """

    try:
        from backend.services.cred_settings_store import resolve_field

        for table in ("na_settings", "td_settings"):
            app_id = str(resolve_field(table, "feishu_app_id") or "").strip()
            app_secret = str(resolve_field(table, "feishu_app_secret") or "").strip()
            if _valid_feishu_app_id(app_id) and _valid_feishu_app_secret(app_secret):
                return app_id, app_secret
        return "", ""
    except Exception:
        return "", ""


def _valid_feishu_app_id(value: str | None) -> bool:
    clean = str(value or "").strip().strip("\"'")
    if _looks_like_placeholder(clean):
        return False
    return bool(re.fullmatch(r"cli_[A-Za-z0-9]{8,}", clean))


def _valid_feishu_app_secret(value: str | None) -> bool:
    clean = str(value or "").strip().strip("\"'")
    if _looks_like_placeholder(clean):
        return False
    return len(clean) >= 16 and bool(re.fullmatch(r"[A-Za-z0-9_-]+", clean))


def _looks_like_placeholder(value: str) -> bool:
    lowered = value.lower()
    return not value or any(token in lowered for token in ("your_", "example", "replace", "xxx", "<", ">"))


def _field_text(value: Any) -> str:
    if isinstance(value, dict) and "value" in value:
        return _field_text(value["value"])
    if isinstance(value, list):
        return "".join(_field_text(item) for item in value).strip()
    if isinstance(value, dict):
        return str(value.get("text") or value.get("name") or "").strip()
    return str(value or "").strip()


def _field_int(value: Any) -> int | None:
    if isinstance(value, dict) and "value" in value:
        return _field_int(value["value"])
    if isinstance(value, list) and value:
        return _field_int(value[0])
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None
