"""自动推送自动化 API。"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.plugins.automation_auto_push import service as svc

router = APIRouter()


class UpdateSettingsRequest(BaseModel):
    feishu_app_id: str | None = None
    feishu_app_secret: str | None = None
    default_receive_id_type: str | None = None
    default_recipients: list[str] | None = None


class UpdateRuleRequest(BaseModel):
    recipients: list[str] | None = None
    enabled: bool | None = None
    push_cron: str | None = None
    top_n: int | None = None
    receive_id_type: str | None = None
    source_code: str | None = None
    filter_start_date: date | str | None = None
    filter_end_date: date | str | None = None
    clear_date_filter: bool = False
    feishu_app_id: str | None = None
    feishu_app_secret: str | None = None


class PushRequest(BaseModel):
    rule_code: str = Field(default=svc.DEFAULT_RULE_CODE)
    dry_run: bool = False
    source_code: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    top_n: int | None = None
    recipients: list[str] | None = None
    receive_id_type: str | None = None


def _iso(d: Any) -> str | None:
    if d is None:
        return None
    if hasattr(d, "isoformat"):
        return d.isoformat()
    text = str(d).strip()
    return text[:10] if text else None


@router.on_event("startup")
def _startup() -> None:
    try:
        svc.ensure_default_rule()
        svc.ensure_ap_settings()
        svc.register_push_jobs()
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def meta() -> dict[str, Any]:
    rule = svc.ensure_default_rule()
    recipients = svc._as_list_json(rule.get("recipients_json"))
    settings = svc.get_ap_settings_public()
    schedule = svc.schedule_status(str(rule.get("code") or svc.DEFAULT_RULE_CODE))
    return {
        "ok": True,
        "feature": "auto-push",
        "default_rule": rule.get("code"),
        "name": rule.get("name"),
        "enabled": bool(rule.get("enabled")),
        "push_cron": rule.get("push_cron"),
        "recipients": recipients,
        "source_code": rule.get("source_code"),
        "top_n": rule.get("top_n"),
        "filter_start_date": _iso(rule.get("filter_start_date")),
        "filter_end_date": _iso(rule.get("filter_end_date")),
        "template_code": rule.get("template_code"),
        "receive_id_type": rule.get("receive_id_type") or "email",
        "last_push_at": str(rule.get("last_push_at") or "") or None,
        "last_status": rule.get("last_status"),
        "sources": svc.available_sources(),
        "schedule": schedule,
        **settings,
    }


@router.get("/settings")
def get_settings() -> dict[str, Any]:
    return {"ok": True, **svc.get_ap_settings_public()}


@router.patch("/settings")
def patch_settings(body: UpdateSettingsRequest) -> dict[str, Any]:
    try:
        item = svc.update_ap_settings(
            feishu_app_id=body.feishu_app_id,
            feishu_app_secret=body.feishu_app_secret,
            default_receive_id_type=body.default_receive_id_type,
            default_recipients=body.default_recipients,
        )
        return {"ok": True, **item}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/rules")
def rules() -> dict[str, Any]:
    return {"ok": True, "items": svc.list_rules()}


@router.patch("/rules/{code}")
def patch_rule(code: str, body: UpdateRuleRequest) -> dict[str, Any]:
    try:
        if body.feishu_app_id is not None or body.feishu_app_secret is not None:
            svc.update_ap_settings(
                feishu_app_id=body.feishu_app_id,
                feishu_app_secret=body.feishu_app_secret,
            )
        row = svc.update_rule(
            code,
            recipients=body.recipients,
            enabled=body.enabled,
            push_cron=body.push_cron,
            top_n=body.top_n,
            receive_id_type=body.receive_id_type,
            source_code=body.source_code,
            filter_start_date=body.filter_start_date,
            filter_end_date=body.filter_end_date,
            clear_date_filter=body.clear_date_filter,
        )
        return {
            "ok": True,
            "item": {
                **{k: row.get(k) for k in row},
                "filter_start_date": _iso(row.get("filter_start_date")),
                "filter_end_date": _iso(row.get("filter_end_date")),
                "recipients": svc._as_list_json(row.get("recipients_json")),
            },
            "settings": svc.get_ap_settings_public(),
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/preview")
def preview(body: PushRequest | None = None) -> dict[str, Any]:
    req = body or PushRequest()
    try:
        return svc.preview_message(
            req.rule_code,
            source_code=req.source_code,
            start_date=req.start_date,
            end_date=req.end_date,
            top_n=req.top_n,
            recipients=req.recipients,
            receive_id_type=req.receive_id_type,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/run")
def run(body: PushRequest | None = None) -> dict[str, Any]:
    req = body or PushRequest()
    try:
        return svc.run_push(
            req.rule_code,
            dry_run=req.dry_run,
            source_code=req.source_code,
            start_date=req.start_date,
            end_date=req.end_date,
            top_n=req.top_n,
            recipients=req.recipients,
            receive_id_type=req.receive_id_type,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/runs")
def runs(limit: int = 20) -> dict[str, Any]:
    return {"ok": True, "items": svc.list_push_runs(limit=limit)}
