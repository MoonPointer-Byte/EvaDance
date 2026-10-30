"""端原生剧目分配只读 dry-run API（配置落库 + 结果落盘）。"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from decimal import Decimal
import os
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.assignment_agent.native_config import load_native_optimizer_config
from backend.assignment_agent.native_dry_run import build_native_dry_run_report
from backend.assignment_agent.native_input import GROUPS, aggregate_native_source_data
from backend.integrations.feishu_scraper.client import FeishuClient
from backend.integrations.feishu_scraper.url_parser import parse_bitable_url
from backend.integrations.satori_scraper.client import SatoriClient
from backend.integrations.satori_scraper.native import scrape_native_allocation_data
from backend.integrations.satori_scraper.url_parser import parse_dashboard_url
from backend.paths import PROJECT_ROOT
from backend.services.cred_settings_store import (
    ensure_row,
    public_row,
    resolve_field,
    resolve_satori_runtime,
    update_row,
)
from backend.services.module_settings import module_data_dir, write_json
from project_env import load_dotenv


router = APIRouter()
GROUP_CONFIG_PATH = PROJECT_ROOT / "config/native_optimizer_groups_2026-08-14.yaml"
NA_TABLE = "na_settings"


class NativeDryRunRequest(BaseModel):
    revenue_start: date
    revenue_end: date
    cumulative_start: date
    cumulative_end: date


class UpdateNaSettingsRequest(BaseModel):
    satori_base_url: str | None = None
    satori_email: str | None = None
    satori_password: str | None = None
    satori_session_cookie: str | None = None
    satori_dashboard_url: str | None = None
    feishu_app_id: str | None = None
    feishu_app_secret: str | None = None
    feishu_bitable_url: str | None = None


def _require(col: str, *fallback_envs: str) -> str:
    val = resolve_field(NA_TABLE, col)
    if val:
        return val
    for name in fallback_envs:
        value = str(os.getenv(name) or "").strip()
        if value:
            return value
    raise ValueError(f"缺少配置: {col}")


def _has_resolved(*cols: str) -> bool:
    return all(bool(resolve_field(NA_TABLE, c)) for c in cols)


def _decimal_text(value: Decimal | None) -> str | None:
    return format(value, "f") if value is not None else None


@router.on_event("startup")
def _startup() -> None:
    try:
        ensure_row(NA_TABLE)
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def native_allocation_meta():
    load_dotenv()
    ensure_row(NA_TABLE)
    satori_runtime = resolve_satori_runtime(NA_TABLE)
    config = load_native_optimizer_config(GROUP_CONFIG_PATH)
    return {
        "mode": "dry-run",
        "write_enabled": False,
        "snapshot_date": config.snapshot_date.isoformat(),
        "source": config.source,
        "groups": {group: list(config.groups[group]) for group in GROUPS},
        "connections": {
            "satori": bool(
                satori_runtime.base_url
                and (
                    satori_runtime.session_cookie
                    or (satori_runtime.email and satori_runtime.password)
                )
            ),
            "dashboard": bool(resolve_field(NA_TABLE, "satori_dashboard_url")),
            "feishu": _has_resolved("feishu_app_id", "feishu_app_secret", "feishu_bitable_url"),
        },
        "settings": public_row(NA_TABLE),
        "rules": {
            "proportional": "消耗 < 10000；无历史数据按 0 处理并提示",
            "equal": "消耗 >= 10000；三组均分，余数给收入最低组",
            "optimizer": "暂不选择组内具体优化师",
        },
    }


@router.get("/settings")
def get_settings() -> dict[str, Any]:
    return {"ok": True, **public_row(NA_TABLE)}


@router.patch("/settings")
def patch_settings(body: UpdateNaSettingsRequest) -> dict[str, Any]:
    try:
        item = update_row(NA_TABLE, body.model_dump(exclude_unset=True))
        return {"ok": True, **item}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/dry-run")
def native_allocation_dry_run(request: NativeDryRunRequest):
    """实时读取两个系统并返回只读建议；不调用任何飞书写接口。"""
    try:
        load_dotenv()
        ensure_row(NA_TABLE)
        satori_runtime = resolve_satori_runtime(NA_TABLE)
        dashboard_url = _require(
            "satori_dashboard_url",
            "NATIVE_SATORI_DASHBOARD_URL",
            "SATORI_DASHBOARD_URL",
        )
        dashboard_id = int(parse_dashboard_url(dashboard_url)["dashboard_id"])
        satori = SatoriClient(
            satori_runtime.base_url,
            satori_runtime.session_cookie,
        )
        if not satori.verify_session(dashboard_id=dashboard_id):
            satori.login(
                satori_runtime.email,
                satori_runtime.password,
            )
        scraped = scrape_native_allocation_data(
            satori,
            dashboard_url,
            revenue_start=request.revenue_start.isoformat(),
            revenue_end=request.revenue_end.isoformat(),
            cumulative_start=request.cumulative_start.isoformat(),
            cumulative_end=request.cumulative_end.isoformat(),
        )

        config = load_native_optimizer_config(GROUP_CONFIG_PATH)
        source = aggregate_native_source_data(
            scraped.revenue,
            scraped.cumulative,
            config.optimizer_rules(),
        )
        parsed = parse_bitable_url(
            _require("feishu_bitable_url", "NATIVE_FEISHU_BITABLE_URL", "FEISHU_BITABLE_URL")
        )
        feishu = FeishuClient(
            _require("feishu_app_id", "NATIVE_FEISHU_APP_ID", "FEISHU_APP_ID"),
            _require("feishu_app_secret", "NATIVE_FEISHU_APP_SECRET", "FEISHU_APP_SECRET"),
        )
        records = feishu.list_records(
            parsed["app_token"],
            parsed["table_id"],
            view_id=parsed.get("view_id"),
        )
        report = build_native_dry_run_report(source, records, config)
        anomaly_counts = Counter(item.code for item in report.anomalies)
        eligible = [item for item in report.matches if not item.assigned_people_ids]
        rows = [
            {
                "record_id": item.record_id,
                "drama_id": item.drama_id,
                "asset_code": item.asset_code,
                "drama_name": item.drama_name,
                "cumulative_spend": _decimal_text(item.cumulative_spend),
                "effective_spend": _decimal_text(item.effective_spend),
                "has_history": item.cumulative_spend is not None,
                "pool": item.pool,
                "suggested_group": item.suggested_group,
                "already_assigned": bool(item.assigned_people_ids),
            }
            for item in report.matches
        ]
        payload = {
            "ok": True,
            "mode": "dry-run",
            "write_performed": False,
            "snapshot_date": report.snapshot_date,
            "periods": {
                "revenue": scraped.revenue_period,
                "cumulative": scraped.cumulative_period,
            },
            "source_rows": {
                "revenue": len(scraped.revenue),
                "cumulative": len(scraped.cumulative),
                "feishu": len(records),
            },
            "summary": {
                "eligible": len(eligible),
                "already_assigned": len(report.matches) - len(eligible),
                "proportional": sum(item.pool == "proportional" for item in eligible),
                "equal": sum(item.pool == "equal" for item in eligible),
                "missing_history": sum(
                    item.cumulative_spend is None for item in eligible
                ),
            },
            "groups": [
                {
                    "group": group,
                    "revenue": _decimal_text(report.group_revenues[group]),
                    "share": _decimal_text(report.group_revenue_shares[group]),
                    "proportional_quota": report.proportional_quotas[group],
                    "equal_quota": report.equal_quotas[group],
                    "total_quota": report.proportional_quotas[group] + report.equal_quotas[group],
                    "members": list(config.groups[group]),
                }
                for group in GROUPS
            ],
            "anomalies": dict(sorted(anomaly_counts.items())),
            "rows": rows,
        }
        day = datetime.now().strftime("%Y-%m-%d")
        stamp = datetime.now().strftime("%H%M%S")
        folder = module_data_dir("automation", "native-allocation", day, f"run_{stamp}")
        write_json(folder / "result.json", payload)
        payload["artifact_dir"] = str(folder)
        return payload
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
