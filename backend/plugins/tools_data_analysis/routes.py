"""数据分析工具 API。"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.plugins.tools_data_analysis import service as svc

router = APIRouter()


class SyncRequest(BaseModel):
    source_code: str = Field(default=svc.DEFAULT_SOURCE_CODE)
    force: bool = False
    start_date: date | None = None
    end_date: date | None = None


class UpdateSourceRequest(BaseModel):
    name: str | None = None
    dashboard_url: str | None = None
    sync_cron: str | None = None
    enabled: bool | None = None


class CreateSourceRequest(BaseModel):
    name: str
    dashboard_url: str
    sync_cron: str = "0 8 * * *"
    schema_kind: str = Field(
        default="spend",
        description="spend=赠金/消耗表结构；optimizer=优化师投放表结构",
    )
    enabled: bool = True


def _serialize_source(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": s.get("code"),
        "name": s.get("name"),
        "dashboard_id": s.get("dashboard_id"),
        "dashboard_group_id": s.get("dashboard_group_id"),
        "dashboard_url": s.get("dashboard_url"),
        "fact_table": s.get("fact_table"),
        "schema_kind": s.get("schema_kind") or ("optimizer" if s.get("code") == "satori_dash_116" else "spend"),
        "enabled": bool(s.get("enabled", 1)),
        "sync_cron": s.get("sync_cron"),
        "last_sync_at": str(s.get("last_sync_at") or "") or None,
        "last_status": s.get("last_status"),
        "last_row_count": s.get("last_row_count"),
        "last_content_hash": s.get("last_content_hash"),
        "observed_columns_json": s.get("observed_columns_json"),
        "updated_at": str(s.get("updated_at") or "") or None,
    }


@router.on_event("startup")
def _startup() -> None:
    try:
        svc.ensure_default_source()
        svc.ensure_da_settings()
        svc.register_sync_jobs()
    except Exception:  # noqa: BLE001
        pass


class UpdateSettingsRequest(BaseModel):
    satori_base_url: str | None = None
    satori_email: str | None = None
    satori_password: str | None = None
    satori_session_cookie: str | None = None


@router.get("/meta")
def meta(source_code: str | None = None) -> dict[str, Any]:
    from backend.db import ping

    default_src = svc.ensure_default_source()
    code = (source_code or "").strip() or str(default_src.get("code") or svc.DEFAULT_SOURCE_CODE)
    try:
        src = svc.get_source(code)
    except RuntimeError:
        src = default_src
    db_info = None
    db_error = None
    try:
        db_info = ping()
    except Exception as exc:  # noqa: BLE001
        db_error = str(exc)
    return {
        "ok": True,
        "feature": "data-analysis",
        "db": "mysql",
        "db_info": db_info,
        "db_error": db_error,
        "default_source": default_src.get("code"),
        "active_source": src.get("code"),
        "dashboard_url": src.get("dashboard_url"),
        "sync_cron": src.get("sync_cron"),
        "last_sync_at": str(src.get("last_sync_at") or "") or None,
        "last_status": src.get("last_status"),
        "last_row_count": src.get("last_row_count"),
        "observed_columns": src.get("observed_columns_json"),
        "fact_table": src.get("fact_table") or svc.DEFAULT_FACT_TABLE,
        "enabled": bool(src.get("enabled", 1)),
        "sources": [_serialize_source(s) for s in svc.list_sources()],
        "settings": svc.get_da_settings_public(),
        "schedule": svc.schedule_status(str(src.get("code") or "")),
    }


@router.get("/settings")
def get_settings() -> dict[str, Any]:
    return {"ok": True, **svc.get_da_settings_public()}


@router.patch("/settings")
def patch_settings(body: UpdateSettingsRequest) -> dict[str, Any]:
    try:
        item = svc.update_da_settings(
            satori_base_url=body.satori_base_url,
            satori_email=body.satori_email,
            satori_password=body.satori_password,
            satori_session_cookie=body.satori_session_cookie,
        )
        return {"ok": True, **item}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/settings/import-chrome-session")
def import_chrome_session() -> dict[str, Any]:
    """从本机 Google Chrome 读取 Satori session 并写入 da_settings。"""
    try:
        item = svc.import_chrome_session(persist=True)
        return {"ok": True, **item}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/sources")
def sources() -> dict[str, Any]:
    return {"ok": True, "items": [_serialize_source(s) for s in svc.list_sources()]}


@router.post("/sources")
def create_source(body: CreateSourceRequest) -> dict[str, Any]:
    try:
        item = svc.create_source(
            name=body.name,
            dashboard_url=body.dashboard_url,
            sync_cron=body.sync_cron,
            schema_kind=body.schema_kind,
            enabled=body.enabled,
        )
        return {
            "ok": True,
            "item": _serialize_source(item),
            "summary": f"已创建数据源 {item.get('code')}",
        }
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/sources/{source_code}")
def get_source(source_code: str) -> dict[str, Any]:
    try:
        return {"ok": True, "item": _serialize_source(svc.get_source(source_code))}
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/sources/{source_code}")
def patch_source(source_code: str, body: UpdateSourceRequest) -> dict[str, Any]:
    try:
        item = svc.update_source(
            source_code,
            name=body.name,
            dashboard_url=body.dashboard_url,
            sync_cron=body.sync_cron,
            enabled=body.enabled,
        )
        return {"ok": True, "item": _serialize_source(item), "summary": f"已更新数据源 {source_code}"}
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sync")
def sync(body: SyncRequest | None = None) -> dict[str, Any]:
    req = body or SyncRequest()
    try:
        return svc.sync_source(
            req.source_code,
            force=req.force,
            start=req.start_date,
            end=req.end_date,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/preview")
def preview(
    source_code: str = svc.DEFAULT_SOURCE_CODE,
    limit: int = 100,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    try:
        return svc.query_preview(source_code, limit=limit, start=start_date, end=end_date)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/runs")
def runs(source_code: str | None = None, limit: int = 20) -> dict[str, Any]:
    return {"ok": True, "items": svc.list_sync_runs(source_code, limit=limit)}
