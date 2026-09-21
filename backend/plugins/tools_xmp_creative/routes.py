"""XMP 创意素材工具 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.plugins.tools_xmp_creative import service as svc

router = APIRouter()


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
    try:
        svc.ensure_xc_settings()
        # 有断点则恢复为 done；否则标中断（避免「重启丢光已拉数据」）
        svc.recover_stale_jobs_on_startup()
        svc.register_schedule_jobs()
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def meta() -> dict[str, Any]:
    settings = svc.get_xc_settings_public()
    return {
        "ok": True,
        "feature": "xmp-creative",
        "jobs": svc.list_jobs(limit=20),
        **{k: v for k, v in settings.items() if k != "ok"},
    }


@router.get("/settings")
def get_settings() -> dict[str, Any]:
    return svc.get_xc_settings_public()


@router.patch("/settings")
def patch_settings(body: SettingsPatch) -> dict[str, Any]:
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
def test_settings() -> dict[str, Any]:
    try:
        return svc.test_xmp_connection()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/folders")
def folders(
    query: str = "",
    folder_type: int | None = None,
    parent_folder_id: int | None = None,
    include_api: bool = False,
) -> dict[str, Any]:
    """查找 folder_id：默认本地反查；include_api=1 才调 folder/list。"""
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
def folders_search(body: FolderSearchRequest) -> dict[str, Any]:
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
async def crawl(body: CrawlRequest) -> dict[str, Any]:
    """立刻返回 job_id；实际拉取在独立线程池，不阻塞其它接口。"""
    try:
        return svc.crawl_videos(
            start_date=body.start_date,
            end_date=body.end_date,
            folder_type=body.folder_type,
            folder_ids=body.folder_ids,
            video_only=False,
            folder_name_contains=None,
            background=True,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs")
def jobs(limit: int = 30) -> dict[str, Any]:
    return {"ok": True, "items": svc.list_jobs(limit=limit)}


@router.get("/jobs/{job_id}")
def job_detail(job_id: str) -> dict[str, Any]:
    try:
        return svc.get_job(job_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc
