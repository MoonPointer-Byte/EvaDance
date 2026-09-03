"""端原生剧目分配只读 dry-run API。"""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal
import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.assignment_agent.native_config import load_native_optimizer_config
from backend.assignment_agent.native_dry_run import build_native_dry_run_report
from backend.assignment_agent.native_input import GROUPS, aggregate_native_source_data
from backend.integrations.feishu_scraper.client import FeishuClient
from backend.integrations.feishu_scraper.url_parser import parse_bitable_url
from backend.integrations.satori_scraper.client import SatoriClient
from backend.integrations.satori_scraper.native import scrape_native_allocation_data
from backend.paths import PROJECT_ROOT
from project_env import load_dotenv


router = APIRouter()
GROUP_CONFIG_PATH = PROJECT_ROOT / "config/native_optimizer_groups_2026-08-14.yaml"


class NativeDryRunRequest(BaseModel):
    revenue_start: date
    revenue_end: date
    cumulative_start: date
    cumulative_end: date


def _env(*names: str) -> str:
    for name in names:
        value = str(os.getenv(name) or "").strip()
        if value:
            return value
    raise ValueError(f"缺少环境变量 {' / '.join(names)}")


def _has(*names: str) -> bool:
    return all(str(os.getenv(name) or "").strip() for name in names)


def _decimal_text(value: Decimal | None) -> str | None:
    return format(value, "f") if value is not None else None


@router.get("/meta")
def native_allocation_meta():
    load_dotenv()
    config = load_native_optimizer_config(GROUP_CONFIG_PATH)
    return {
        "mode": "dry-run",
        "write_enabled": False,
        "snapshot_date": config.snapshot_date.isoformat(),
        "source": config.source,
        "groups": {group: list(config.groups[group]) for group in GROUPS},
        "connections": {
            "satori": _has("SATORI_BASE_URL", "SATORI_EMAIL", "SATORI_PASSWORD"),
            "dashboard": _has("NATIVE_SATORI_DASHBOARD_URL") or _has("SATORI_DASHBOARD_URL"),
            "feishu": _has("NATIVE_FEISHU_APP_ID", "NATIVE_FEISHU_APP_SECRET", "NATIVE_FEISHU_BITABLE_URL")
            or _has("FEISHU_APP_ID", "FEISHU_APP_SECRET", "FEISHU_BITABLE_URL"),
        },
        "rules": {
            "proportional": "消耗 < 10000；无历史数据按 0 处理并提示",
            "equal": "消耗 >= 10000；三组均分，余数给收入最低组",
            "optimizer": "暂不选择组内具体优化师",
        },
    }


@router.post("/dry-run")
def native_allocation_dry_run(request: NativeDryRunRequest):
    """实时读取两个系统并返回只读建议；不调用任何飞书写接口。"""
    try:
        load_dotenv()
        satori = SatoriClient(_env("SATORI_BASE_URL"), os.getenv("SATORI_SESSION_COOKIE"))
        if not satori.verify_session():
            satori.login(_env("SATORI_EMAIL"), _env("SATORI_PASSWORD"))
        scraped = scrape_native_allocation_data(
            satori,
            _env("NATIVE_SATORI_DASHBOARD_URL", "SATORI_DASHBOARD_URL"),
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
        parsed = parse_bitable_url(_env("NATIVE_FEISHU_BITABLE_URL", "FEISHU_BITABLE_URL"))
        feishu = FeishuClient(
            _env("NATIVE_FEISHU_APP_ID", "FEISHU_APP_ID"),
            _env("NATIVE_FEISHU_APP_SECRET", "FEISHU_APP_SECRET"),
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
        return {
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
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
