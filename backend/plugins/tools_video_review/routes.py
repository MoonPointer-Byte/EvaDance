"""视频审核 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.plugins.tools_video_review import service as svc
from backend.services.module_settings import require_shared_config_manager, shared_config_response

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
    # The plugin's unauthenticated review is not an unrestricted public report.
    # Only the original random submission UUID grants access to exactly its job.
    if owner is None and uid is None and user.get("username") == "video-review-plugin":
        from backend.integrations.video_review.submissions import authorizes_guest_job
        if authorizes_guest_job(svc.jobs_root().parent,
                                request.headers.get("x-eva-review-request-id"), job_id):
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
    request_id: str | None = None
    review_version: str | None = None
    materials: list[dict[str, Any]] = Field(default_factory=list,max_length=100)
    # Separate, unverified names/Local IDs from the central index.
    catalog_candidates: list[dict[str, Any]] = Field(default_factory=list,max_length=100)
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
    save_to_selected_folder: bool = False
    """本次审核完成后另存一份到该 EVA 后端本机配置的日期目录。"""
    workers: int | None = None
    frame_workers: int | None = None
    batch_size: int | None = None
    batch_pause: float | None = None


class BatchStartRequest(BaseModel):
    client_key: str = Field(min_length=8, max_length=100)
    urls: list[str] = Field(min_length=1, max_length=10000)
    url_names: dict[str, str] = Field(default_factory=dict)
    catalog_candidates: list[dict[str, Any]] = Field(default_factory=list, max_length=10000)
    mode: str = "turbo"
    lang: str = ""
    blooper: bool = True
    cncheck: bool = True
    stylecheck: bool = True
    contcheck: bool = True
    violcheck: bool = True
    viol_region: str = "general"
    soft_continue: bool = True
    review_version: str = Field(min_length=8, max_length=80)
    save_to_selected_folder: bool = False


def _require_batch_user(request: Request) -> int:
    # Explicit authentication is critical for a durable, paid, long-running queue.
    # Unauthenticated extension guest permissions are not sufficient.
    user = _request_user(request)
    uid = _owner_id(request)
    if uid is None or user.get("username") == "video-review-plugin":
        raise HTTPException(401, "服务端批量审核请先登录 EVA 账号")
    return uid


@router.post("/batches")
def batch_submit(body: BatchStartRequest, request: Request) -> dict[str, Any]:
    from backend.plugins.tools_video_review import batch_queue
    owner = _require_batch_user(request)
    if body.catalog_candidates:
        from backend.plugins.tools_xmp_creative.materials import check_user
        check_user(_request_user(request))
    try:
        return batch_queue.submit(owner_id=owner,client_key=body.client_key,
                                  urls=body.urls,names=body.url_names,candidates=body.catalog_candidates,
                                  options=body.model_dump(exclude={"client_key","urls","url_names","catalog_candidates"}))
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503,str(exc)) from exc


@router.get("/batches")
def batch_list(request: Request, limit: int=20) -> dict[str, Any]:
    from backend.plugins.tools_video_review import batch_queue
    owner=_require_batch_user(request)
    if not batch_queue.accepts_submissions():
        raise HTTPException(503,"服务端批量调度尚未启用")
    return {"ok":True,"items":batch_queue.list_own(owner,limit)}


@router.get("/batches/{batch_id}")
def batch_detail(batch_id: str, request: Request) -> dict[str, Any]:
    from backend.plugins.tools_video_review import batch_queue
    owner=_require_batch_user(request)
    if not batch_queue.accepts_submissions():
        raise HTTPException(503,"服务端批量调度尚未启用")
    try:
        return batch_queue.status(batch_id,owner)
    except LookupError as exc:
        raise HTTPException(404,str(exc)) from exc


class StopRequest(BaseModel):
    job_id: str | None = None


@router.on_event("startup")
def _startup() -> None:
    try:
        svc.ensure_vr_settings()
        svc.ensure_project_dirs()
        svc.reap_stale_running_jobs()
        # Never destroy migrated report/job files when a newer backend starts.
        import os
        if os.getenv("EVA_ALLOW_STARTUP_WORKSPACE_PRUNE") == "1":
            svc.prune_video_review_workspace(migrate_xlsx=True)
            svc.purge_loadtest_jobs()
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def meta(request: Request) -> dict[str, Any]:
    return svc.meta(owner_user_id=_owner_id(request))


@router.get("/settings")
def get_settings(request: Request) -> dict[str, Any]:
    return shared_config_response(svc.get_vr_settings_public(), request)


class ModelsBody(BaseModel):
    api_base_url: str | None = None
    api_key: str | None = None


@router.post("/settings/models")
def list_models(request: Request, body: ModelsBody = ModelsBody()) -> dict[str, Any]:
    """从中转站拉取可用模型列表，供设置页自选。"""
    require_shared_config_manager(request)
    try:
        return svc.list_provider_models(base_url=body.api_base_url, api_key=body.api_key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/settings")
def patch_settings(body: SettingsPatch, request: Request) -> dict[str, Any]:
    require_shared_config_manager(request)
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


def _ensure_local_output_settings_request(request: Request, *, write: bool = False) -> None:
    """Local EVA account operation only; guest extension cannot change disk paths.

    Require a loopback app origin for writes; an external browser connected
    to a coworker's LAN server cannot choose arbitrary server folders.
    """
    from urllib.parse import urlsplit
    import ipaddress

    user = _request_user(request)
    if user.get("id") is None:
        raise HTTPException(403, "请先登录本机 EVA 平台")
    host = request.client.host if request.client else ""
    try:
        local_peer = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local_peer = host == "localhost"
    if not local_peer:
        raise HTTPException(403, "仅允许本机 EVA 修改报告输出目录")
    if write:
        origin = request.headers.get("origin", "")
        parsed = urlsplit(origin)
        if parsed.scheme not in ("http", "https") or parsed.hostname not in (
            "127.0.0.1", "::1", "localhost"
        ):
            raise HTTPException(403, "请在本机 EVA 页面选择文件夹")


class ReportOutputFolderBody(BaseModel):
    directory: str = Field(min_length=1, max_length=2048)


@router.get("/local-report-output")
def local_report_output(request: Request) -> dict[str, Any]:
    _ensure_local_output_settings_request(request)
    from backend.plugins.tools_video_review.report_output import get_output_config
    return get_output_config()


@router.post("/local-report-output/choose")
def choose_local_report_output(request: Request) -> dict[str, Any]:
    _ensure_local_output_settings_request(request, write=True)
    from backend.plugins.tools_video_review.report_output import choose_output_folder_macos
    try:
        return choose_output_folder_macos()
    except (ValueError, OSError, RuntimeError) as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.put("/local-report-output")
def set_local_report_output(request: Request, body: ReportOutputFolderBody) -> dict[str, Any]:
    _ensure_local_output_settings_request(request, write=True)
    from backend.plugins.tools_video_review.report_output import save_output_folder
    try:
        return save_output_folder(body.directory)
    except (ValueError, OSError) as exc:
        raise HTTPException(400, detail=str(exc)) from exc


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


@router.post("/policy")
def review_policy(body: StartRequest) -> dict[str, Any]:
    return svc.review_policy(body.model_dump())


class QualityStatusRequest(BaseModel):
    review_version: str
    materials: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


@router.post("/quality/status")
def quality_status(body: QualityStatusRequest, request: Request):
    from backend.plugins.tools_xmp_creative.materials import check_user
    from backend.plugins.tools_video_review import review_registry
    check_user(_request_user(request))
    return review_registry.query(body.materials, body.review_version)


class PageMaterialRequest(BaseModel):
    material: dict[str, Any]


@router.post("/page-materials/check-link")
def check_page_link(body: PageMaterialRequest, request: Request) -> dict[str, Any]:
    from backend.plugins.tools_xmp_creative.materials import check_user
    from backend.integrations.video_review.page_materials import check_link
    check_user(_request_user(request))
    try: return check_link(body.material)
    except Exception as exc: raise HTTPException(400, '视频地址检查失败（%s）；未提交审核' % type(exc).__name__) from exc


@router.post("/page-materials/prepare")
def prepare_page_material(body: PageMaterialRequest, request: Request) -> dict[str, Any]:
    from backend.integrations.video_review.preparations import begin
    from pathlib import Path
    from backend.plugins.tools_xmp_creative.materials import check_user
    check_user(_request_user(request))
    owner = _owner_id(request)
    if owner is None: raise HTTPException(401, '请登录 EVA 后核验页面素材')
    try:
        row = svc.ensure_vr_settings()
        ffdir = svc.resolve_ffmpeg_dir(str(row.get('ffmpeg_dir') or ''))
        if not ffdir: raise ValueError('找不到 ffprobe，无法核验视频；未提交审核')
        return begin(body.material, owner, svc.uploads_root(), Path(ffdir) / 'ffprobe')
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/page-materials/preparations/{preparation_id}")
def page_material_preparation(preparation_id: str, request: Request) -> dict[str, Any]:
    from backend.integrations.video_review.preparations import lookup
    from backend.plugins.tools_xmp_creative.materials import check_user
    check_user(_request_user(request))
    try: return lookup(preparation_id, _owner_id(request), svc.uploads_root())
    except ValueError as exc: raise HTTPException(404, str(exc)) from exc


@router.get("/submissions/{request_id}")
def submission(request_id: str, request: Request) -> dict[str, Any]:
    from backend.integrations.video_review.submissions import lookup
    try: return lookup(svc.jobs_root().parent, _owner_id(request), request_id)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc


@router.post("/start")
def start(body: StartRequest, request: Request) -> dict[str, Any]:
    from backend.integrations.video_review import submissions
    owner, request_id = _owner_id(request), body.request_id
    if request_id:
        try:
            prior = submissions.begin(svc.jobs_root().parent, owner, request_id, body.model_dump())
            if prior: return prior
        except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    dispatched = False
    try:
        payload = body.model_dump()
        if body.materials:
            from backend.plugins.tools_xmp_creative.materials import validate_submission,request_query
            from backend.integrations.video_review.material_identity import canonical_url
            page = [m for m in body.materials if m.get('metadata_source') == 'xmp_page_verified']
            official = [m for m in body.materials if m not in page]
            verified=validate_submission(official,_request_user(request),resolver=lambda ids,user,force:request_query(request,ids,force=force))
            if page:
                from backend.plugins.tools_xmp_creative.materials import check_user
                from backend.integrations.video_review.page_materials import validate_receipts
                check_user(_request_user(request))
                page_records, prepared = validate_receipts(page, _owner_id(request), svc.uploads_root())
                verified += page_records
                payload['_prepared_inputs'] = prepared
            previous={canonical_url(m.get('video_url')) for m in body.materials if m.get('platform')=='xmp'}
            payload['urls']=list(dict.fromkeys([u for u in body.urls if canonical_url(u) not in previous]+[m['video_url'] for m in verified]))
            payload['inputs']=[u for u in body.inputs if canonical_url(u) not in previous]
            payload['materials']=verified
        if body.catalog_candidates:
            from backend.plugins.tools_video_review.catalog_candidates import validate_catalog_candidates
            from backend.integrations.video_review.material_identity import canonical_url
            raw_inputs = list(payload.get('urls') or []) + list(payload.get('inputs') or [])
            from backend.plugins.tools_xmp_creative.materials import request_query
            hints = validate_catalog_candidates(
                body.catalog_candidates, raw_inputs, _request_user(request),
                live_lookup=lambda ids: request_query(request, ids, force=True))
            already = {canonical_url(r.get('video_url')) for r in payload.get('materials') or []}
            if any(canonical_url(m['video_url']) in already for m in hints):
                raise HTTPException(409, '同一视频同时提供官方身份和候选信息，请重新导入')
            payload['materials'] = list(payload.get('materials') or []) + hints
        # The hints are stored only in materials; never promoted to official review identity.
        payload.pop('catalog_candidates', None)
        # drop Nones for optional ints
        payload = {k: v for k, v in payload.items() if v is not None}
        owner = _owner_id(request)
        if owner is not None:
            payload["owner_user_id"] = owner
        dispatched = True
        result = svc.start_job(payload)
        if request_id: submissions.finish(svc.jobs_root().parent, owner, request_id, 'accepted', result)
        return result
    except svc.ReviewNotStarted as exc:
        if request_id: submissions.finish(svc.jobs_root().parent, owner, request_id, 'rejected', {'detail':str(exc)})
        raise HTTPException(400, str(exc)) from exc
    except HTTPException as exc:
        if request_id and not dispatched: submissions.finish(svc.jobs_root().parent, owner, request_id, 'rejected', {'detail':str(exc.detail)})
        raise
    except Exception as exc:  # noqa: BLE001
        # Once start_job is entered an exception may follow task creation; keep pending conservatively.
        if request_id and not dispatched: submissions.finish(svc.jobs_root().parent, owner, request_id, 'rejected', {'detail':str(exc)})
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stop")
def stop(request: Request, body: StopRequest = StopRequest()) -> dict[str, Any]:
    from backend.auth.resource_isolation import can_view_all_resources
    if body.job_id:
        _ensure_job_readable(request, body.job_id)
    elif not can_view_all_resources(_request_user(request)):
        raise HTTPException(status_code=403, detail="只能停止有权访问的指定审核任务")
    return svc.stop_job(job_id=body.job_id)


@router.get("/jobs")
def jobs(request: Request, limit: int = 30) -> dict[str, Any]:
    from backend.auth.resource_isolation import can_view_all_resources
    user = _request_user(request)
    if can_view_all_resources(user):
        return {"ok": True, "items": svc.list_jobs(limit=limit)}
    owner = _owner_id(request)
    if owner is None:
        # Never expose all shared jobs to the unauthenticated Chrome extension.
        return {"ok": True, "items": []}
    return {"ok": True, "items": svc.list_jobs(limit=limit, owner_user_id=owner)}


@router.get("/jobs/{job_id}/status")
def job_status(job_id: str, request: Request) -> dict[str, Any]:
    """Small, authenticated progress probe for queue backpressure.

    Same owner/capability rules as the full detail endpoint; no logs, report
    paths, XMP metadata or other user details are returned.
    """
    from backend.auth.resource_isolation import can_view_all_resources
    try:
        state = svc.get_job_status(job_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    user = _request_user(request)
    owner = state.get("owner_user_id")
    uid = _owner_id(request)
    allowed = can_view_all_resources(user) or (
        uid is not None and owner is not None and int(owner) == int(uid))
    if not allowed and owner is None and uid is None and user.get("username") == "video-review-plugin":
        from backend.integrations.video_review.submissions import authorizes_guest_job
        allowed = authorizes_guest_job(
            svc.jobs_root().parent, request.headers.get("x-eva-review-request-id"), job_id)
    if not allowed:
        raise HTTPException(status_code=403, detail="无权查看该任务资源")
    return {"ok": True, "job_id": state["job_id"], "status": state["status"]}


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


from .cleanup_routes import router as cleanup_router
router.include_router(cleanup_router)
