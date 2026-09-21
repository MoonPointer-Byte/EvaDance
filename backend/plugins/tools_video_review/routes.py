"""视频审核 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.plugins.tools_video_review import service as svc

router = APIRouter()


def _owner_id(request: Request) -> int | None:
    user = getattr(request.state, "user", None) or {}
    try:
        return int(user["id"]) if user.get("id") is not None else None
    except (TypeError, ValueError, KeyError):
        return None


def _request_user(request: Request) -> dict:
    return getattr(request.state, "user", None) or {}


def _ensure_job_readable(request: Request, job_id: str) -> dict[str, Any]:
    """非美团/非管理员只能访问本人任务。"""
    from backend.auth.resource_isolation import can_view_all_resources

    detail = svc.get_job(job_id)
    user = _request_user(request)
    if can_view_all_resources(user):
        return detail
    owner = detail.get("owner_user_id")
    uid = _owner_id(request)
    if uid is not None and owner is not None and int(owner) == int(uid):
        return detail
    raise HTTPException(status_code=403, detail="无权查看该任务资源")


class SettingsPatch(BaseModel):
    api_base_url: str | None = None
    api_key: str | None = None
    model_name: str | None = None
    ffmpeg_dir: str | None = None
    default_lang: str | None = None
    default_mode: str | None = None
    default_blooper: bool | None = None
    default_cncheck: bool | None = None
    default_stylecheck: bool | None = None
    default_contcheck: bool | None = None
    default_violcheck: bool | None = None
    default_viol_region: str | None = None


class ScanRequest(BaseModel):
    inputs: list[str] = Field(default_factory=list)


class StartRequest(BaseModel):
    inputs: list[str] = Field(default_factory=list)
    """本地路径或 http(s) 直链；链接开审时仅写入任务临时目录，审完删除，不进素材库。"""
    urls: list[str] = Field(default_factory=list)
    """同 inputs 中的链接，语义更明确。"""
    url_headers: dict[str, str] | None = None
    """可选：拉取链接时附加 Cookie/Authorization（用于素材站鉴权）。"""
    url_names: dict[str, str] | None = None
    """可选：url → 展示文件名（如 XMP material_name），写入报告「文件名」列。"""
    mode: str = "turbo"
    lang: str = ""
    blooper: bool = True
    cncheck: bool = True
    stylecheck: bool = True
    contcheck: bool = True
    violcheck: bool = True
    viol_region: str = "general"
    soft_continue: bool = True
    """素材站广告默认不因「缺续集字样」判异常（短剧文件夹批量质检可显式传 false）。"""
    workers: int | None = None
    frame_workers: int | None = None
    batch_size: int | None = None
    batch_pause: float | None = None


class StopRequest(BaseModel):
    job_id: str | None = None


@router.on_event("startup")
def _startup() -> None:
    try:
        svc.ensure_vr_settings()
        svc.ensure_project_dirs()
        svc.reap_stale_running_jobs()
        svc.prune_video_review_workspace(migrate_xlsx=True)
        # 清理此前压测留下的 stub 任务，避免「近期任务」被刷屏
        svc.purge_loadtest_jobs()
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def meta(request: Request) -> dict[str, Any]:
    return svc.meta(owner_user_id=_owner_id(request))


@router.get("/settings")
def get_settings() -> dict[str, Any]:
    return svc.get_vr_settings_public()


class ModelsBody(BaseModel):
    api_base_url: str | None = None
    api_key: str | None = None


@router.post("/settings/models")
def list_models(body: ModelsBody = ModelsBody()) -> dict[str, Any]:
    """从中转站拉取可用模型列表，供设置页自选。"""
    try:
        return svc.list_provider_models(base_url=body.api_base_url, api_key=body.api_key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/settings")
def patch_settings(body: SettingsPatch) -> dict[str, Any]:
    try:
        return {
            "ok": True,
            **svc.update_vr_settings(
                api_base_url=body.api_base_url,
                api_key=body.api_key,
                model_name=body.model_name,
                ffmpeg_dir=body.ffmpeg_dir,
                default_lang=body.default_lang,
                default_mode=body.default_mode,
                default_blooper=body.default_blooper,
                default_cncheck=body.default_cncheck,
                default_stylecheck=body.default_stylecheck,
                default_contcheck=body.default_contcheck,
                default_violcheck=body.default_violcheck,
                default_viol_region=body.default_viol_region,
            ),
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/scan")
def scan(body: ScanRequest) -> dict[str, Any]:
    return svc.scan_inputs(body.inputs)


@router.post("/upload")
async def upload(
    files: list[UploadFile] = File(...),
    relpaths: list[str] | None = Form(default=None),
) -> dict[str, Any]:
    """浏览器 multipart 上传到服务端；局域网 / 部署 / 穿透均可使用。"""
    try:
        # FastAPI 在未传 Form 字段时可能给 None；统一成 list
        rels: list[str] | None = None
        if relpaths is not None:
            rels = [str(x or "") for x in (relpaths if isinstance(relpaths, list) else [relpaths])]
        return await svc.save_uploaded_videos(files, relpaths=rels)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/name-map")
async def name_map(file: UploadFile = File(...)) -> dict[str, Any]:
    """解析 CSV / XLSX（含 name + video_url/file_url），返回 url → 展示名。"""
    try:
        data = await file.read()
        return svc.parse_name_map_upload(filename=file.filename or "map.csv", data=data)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/pick")
def pick() -> dict[str, Any]:
    try:
        return svc.pick_folders_macos()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/start")
def start(body: StartRequest, request: Request) -> dict[str, Any]:
    try:
        payload = body.model_dump()
        # drop Nones for optional ints
        payload = {k: v for k, v in payload.items() if v is not None}
        owner = _owner_id(request)
        if owner is not None:
            payload["owner_user_id"] = owner
        return svc.start_job(payload)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stop")
def stop(body: StopRequest = StopRequest()) -> dict[str, Any]:
    return svc.stop_job(job_id=body.job_id)


@router.get("/jobs")
def jobs(request: Request, limit: int = 30) -> dict[str, Any]:
    return {"ok": True, "items": svc.list_jobs(limit=limit, owner_user_id=_owner_id(request))}


@router.get("/jobs/{job_id}")
def job_detail(job_id: str, request: Request) -> dict[str, Any]:
    try:
        return _ensure_job_readable(request, job_id)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/jobs/{job_id}/report/preview")
def preview_report(
    job_id: str, request: Request, idx: int = 0, sheet: int = 0, limit: int = 300
) -> dict[str, Any]:
    try:
        _ensure_job_readable(request, job_id)
        return svc.preview_report(job_id, idx=idx, sheet=sheet, limit=limit)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs/{job_id}/report")
def download_report(job_id: str, request: Request, idx: int = 0):
    try:
        detail = _ensure_job_readable(request, job_id)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    paths = detail.get("report_paths") or []
    if idx < 0 or idx >= len(paths):
        raise HTTPException(status_code=404, detail="报告尚未生成")
    path = paths[idx]
    from pathlib import Path

    p = Path(path)
    if not p.is_file():
        raise HTTPException(status_code=404, detail="报告文件不存在")
    return FileResponse(
        path=str(p),
        filename=p.name,
        # octet-stream + attachment：避免浏览器用 WPS/Office 插件直接打开
        media_type="application/octet-stream",
        content_disposition_type="attachment",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
