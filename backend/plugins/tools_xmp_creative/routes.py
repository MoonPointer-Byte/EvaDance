"""XMP 创意素材工具 API。"""

from __future__ import annotations

from typing import Any
import os

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.plugins.tools_xmp_creative import service as svc

router = APIRouter()
from .catalog_routes import router as catalog_router
router.include_router(catalog_router)

def require_xmp_access(request: Request) -> None:
    """Module approval is the complete XMP permission, not an admin role."""
    from .materials import check_user
    check_user(getattr(request.state, "user", None))


class MaterialResolve(BaseModel):
    local_ids: list[str] = Field(min_length=1,max_length=100)
    force: bool = False

class MaterialUrls(BaseModel):
    urls: list[str] = Field(min_length=1,max_length=100)

@router.post('/materials/resolve')
def materials_resolve(body:MaterialResolve,request:Request):
    from .materials import request_query
    return request_query(request,body.local_ids,force=body.force)

@router.post('/materials/lookup-url')
def materials_urls(body:MaterialUrls,request:Request):
    from .materials import request_query
    return request_query(request,body.urls,urls=True)


class SettingsPatch(BaseModel):
    client_id: str | None = None
    client_secret: str | None = None
    api_base: str | None = None
    folder_type: int | None = Field(default=None, description="1=我的素材库 2=企业素材库")
    use_system_proxy: bool | None = None
    schedule_enabled: bool | None = None
    schedule_cron: str | None = Field(default=None, description="5 段 cron，默认 0 7 * * *")
    schedule_lookback_days: int | None = Field(default=None, ge=1, le=30)


class CrawlRequest(BaseModel):
    start_date: str | None = Field(default=None, description="YYYY-MM-DD；与 folder_ids 至少填一类")
    end_date: str | None = Field(default=None, description="YYYY-MM-DD；与 start_date 成对")
    folder_ids: list[int] | None = Field(
        default=None,
        description="Open API folder_id 数组；传入后在 material/list 服务端过滤",
    )
    # 以下字段保留兼容旧客户端
    video_only: bool = False
    folder_type: int | None = None
    lookback_days: int | None = None
    folder_name_contains: str | None = None


class FolderSearchRequest(BaseModel):
    query: str = ""
    folder_type: int | None = None
    parent_folder_id: int | None = None
    include_api: bool = False


@router.on_event("startup")
def _startup() -> None:
    if os.getenv("EVA_XMP_DEV_READ_ONLY") == "1":
        return  # isolated frontend/API testing may not mutate shared MySQL
    try:
        svc.ensure_xc_settings()
        # 保留断点；共享running状态不能仅凭本机重启判定中断
        svc.recover_stale_jobs_on_startup()
        svc.register_schedule_jobs()
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def meta(request: Request) -> dict[str, Any]:
    require_xmp_access(request)
    settings = svc.get_xc_settings_public()
    return {
        "ok": True,
        "feature": "xmp-creative",
        "jobs": svc.list_jobs(limit=20),
        **{k: v for k, v in settings.items() if k != "ok"},
    }


@router.get("/settings")
def get_settings(request: Request) -> dict[str, Any]:
    require_xmp_access(request)
    return {**svc.get_xc_settings_public(), "can_edit_shared": True, "configuration_scope": "approved_xmp_user"}


@router.patch("/settings")
def patch_settings(body: SettingsPatch, request: Request) -> dict[str, Any]:
    require_xmp_access(request)
    try:
        return {
            "ok": True,
            **svc.update_xc_settings(
                client_id=body.client_id,
                client_secret=body.client_secret,
                api_base=body.api_base,
                folder_type=body.folder_type,
                use_system_proxy=body.use_system_proxy,
                schedule_enabled=body.schedule_enabled,
                schedule_cron=body.schedule_cron,
                schedule_lookback_days=body.schedule_lookback_days,
            ),
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/settings/test")
def test_settings(request: Request) -> dict[str, Any]:
    require_xmp_access(request)
    try:
        return svc.test_xmp_connection()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/folders")
def folders(
    request: Request,
    query: str = "",
    folder_type: int | None = None,
    parent_folder_id: int | None = None,
    include_api: bool = False,
) -> dict[str, Any]:
    """查找 folder_id：默认本地反查；include_api=1 才调 folder/list。"""
    require_xmp_access(request)
    try:
        return svc.search_folders(
            query=query,
            folder_type=folder_type,
            parent_folder_id=parent_folder_id,
            include_api=include_api,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/folders/search")
def folders_search(body: FolderSearchRequest, request: Request) -> dict[str, Any]:
    require_xmp_access(request)
    try:
        return svc.search_folders(
            query=body.query,
            folder_type=body.folder_type,
            parent_folder_id=body.parent_folder_id,
            include_api=bool(body.include_api),
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/crawl")
async def crawl(body: CrawlRequest, request: Request) -> dict[str, Any]:
    """立刻返回 job_id；实际拉取在独立线程池，不阻塞其它接口。"""
    require_xmp_access(request)
    try:
        # Every user (including on Mac mini) submits a durable request via
        # the existing EVA-authenticated shared MySQL connection. Only the
        # explicitly enabled Mac mini owner worker calls XMP's real API.
        from .central_queue import submit
        return submit(request.state.user, body.model_dump(exclude_none=True))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs")
def jobs(request: Request, limit: int = 30) -> dict[str, Any]:
    require_xmp_access(request)
    from .central_queue import list_requests
    try:
        requests = list_requests(limit=limit)
    except Exception:
        # Existing XMP scheduled jobs remain visible before the queue's
        # controlled central schema migration is deployed.
        requests = []
    request_ids = {r["job_id"] for r in requests}
    historical = [r for r in svc.list_jobs(limit=limit)
                  if r["job_id"] not in request_ids]
    return {"ok": True, "items": (requests + historical)[:max(1, min(limit, 100))]}


@router.get("/jobs/{job_id}")
def job_detail(job_id: str, request: Request) -> dict[str, Any]:
    require_xmp_access(request)
    try:
        from .central_queue import get_request
        try:
            queued = get_request(job_id)
        except Exception:
            queued = None  # queue may not yet have been migrated
        return queued if queued else svc.get_job(job_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc
