"""定时任务调度 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.plugins.automation_scheduler import service as svc

router = APIRouter()


class SettingsPatch(BaseModel):
    timezone: str | None = None


class JobUpsert(BaseModel):
    code: str
    name: str | None = None
    pipeline_kind: str | None = None
    cron_expr: str | None = None
    enabled: bool | None = None
    args: dict[str, Any] | None = None


@router.on_event("startup")
def _startup() -> None:
    try:
        svc.ensure_sch_settings()
        svc.register_user_jobs()
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def meta() -> dict[str, Any]:
    settings = svc.ensure_sch_settings()
    return {
        "ok": True,
        "feature": "scheduler",
        "pipelines": svc.pipeline_options(),
        "jobs": svc.list_jobs(),
        "platform_jobs": svc.list_platform_jobs(),
        **settings,
    }


@router.get("/settings")
def get_settings() -> dict[str, Any]:
    return svc.get_sch_settings_public()


@router.patch("/settings")
def patch_settings(body: SettingsPatch) -> dict[str, Any]:
    try:
        item = svc.update_sch_settings(timezone=body.timezone)
        return {"ok": True, **item}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs")
def jobs() -> dict[str, Any]:
    return {"ok": True, "items": svc.list_jobs(), "platform_jobs": svc.list_platform_jobs()}


@router.post("/jobs")
def create_or_update_job(body: JobUpsert) -> dict[str, Any]:
    try:
        item = svc.upsert_job(
            body.code,
            name=body.name,
            pipeline_kind=body.pipeline_kind,
            cron_expr=body.cron_expr,
            enabled=body.enabled,
            args=body.args,
        )
        return {"ok": True, "item": item, "summary": f"任务 {item.get('code')} 已保存"}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/jobs/{code}")
def remove_job(code: str) -> dict[str, Any]:
    try:
        svc.delete_job(code)
        return {"ok": True, "summary": f"已删除 {code}"}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{code}/run")
def run_now(code: str) -> dict[str, Any]:
    try:
        return svc.run_job_now(code)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
