"""工具 API：BI 数据抓取、飞书数据抓取。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import math
import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.paths import CONFIG_PATH
from backend.integrations.feishu_scraper.scraper import get_feishu_config, list_field_names, scrape_bitable
from backend.integrations.feishu_scraper.settings import get_saved_feishu_sources, load_config as load_feishu_root_config
from backend.integrations.satori_scraper.config_manager import (
    APPCODE_OPTIONS,
    CYCLE_OPTIONS,
    build_filters,
    get_effective_config,
    delete_bi_source,
    get_saved_bi_sources,
    inspect_dashboard,
    list_dashboard_group_items,
    list_output_files,
    load_config as load_satori_config,
    read_filters_from_config,
    run_scrape_with_filters,
    save_bi_source,
)
from backend.integrations.satori_scraper.scraper import DEFAULT_TARGET_COLUMNS
from backend.services.cred_settings_store import (
    apply_env_from_table,
    ensure_row,
    public_row,
    resolve_satori_runtime,
    resolve_field,
    update_row,
)

router = APIRouter()
TD_TABLE = "td_settings"


class TdSettingsRequest(BaseModel):
    satori_base_url: str | None = None
    satori_email: str | None = None
    satori_password: str | None = None
    satori_session_cookie: str | None = None
    bi_output_dir: str | None = None
    feishu_app_id: str | None = None
    feishu_app_secret: str | None = None
    feishu_output_dir: str | None = None


def _td_satori_runtime() -> dict[str, str]:
    try:
        return resolve_satori_runtime(TD_TABLE).as_config()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _apply_td_feishu_runtime() -> None:
    ensure_row(TD_TABLE)
    apply_env_from_table(
        TD_TABLE,
        include_fields={"feishu_app_id", "feishu_app_secret"},
    )
    feishu_dir = resolve_field(TD_TABLE, "feishu_output_dir") or "./data/feishu"
    import os

    os.environ.setdefault("TD_FEISHU_OUTPUT_DIR", feishu_dir)


def _json_safe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if pd.isna(value):
        return None
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            return str(value)
    return value


def _df_preview(df: pd.DataFrame, limit: int = 100) -> dict[str, Any]:
    preview_df = df.head(limit).copy()
    columns = [str(c) for c in preview_df.columns]
    rows = [
        {col: _json_safe(row[col]) for col in columns}
        for _, row in preview_df.iterrows()
    ]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": int(len(df)),
        "preview_count": len(rows),
    }


class BiScrapeRequest(BaseModel):
    start_date: str = Field(..., description="YYYY-MM-DD")
    end_date: str = Field(..., description="YYYY-MM-DD")
    cycle: str = "累计"
    appcodes: list[str] = Field(default_factory=lambda: list(APPCODE_OPTIONS))
    copyright: list[str] = Field(default_factory=lambda: ["ALL"])
    persist: bool = True
    dashboard_url: str | None = None
    dashboard_id: int | None = None
    widget_index: int = 0
    target_columns: list[str] | None = None
    all_columns: bool = False
    filename_prefix: str | None = None


class BiInspectRequest(BaseModel):
    dashboard_url: str | None = None
    dashboard_id: int | None = None


class BiSourceSaveRequest(BaseModel):
    label: str = "未命名仪表盘"
    url: str


class FeishuScrapeRequest(BaseModel):
    persist: bool = True


@router.get("/bi/meta")
def bi_meta():
    runtime = _td_satori_runtime()
    config = load_satori_config(CONFIG_PATH)
    effective = get_effective_config(CONFIG_PATH, runtime_config=runtime)
    filters = read_filters_from_config(config)
    today = date.today().isoformat()
    return {
        "appcode_options": APPCODE_OPTIONS,
        "cycle_options": CYCLE_OPTIONS,
        "default_columns": config.get("target_columns") or DEFAULT_TARGET_COLUMNS,
        "today": today,
        # 页面初始日期固定为当天，不再沿用 config 里的历史区间
        "filters": {
            **filters,
            "start_date": today,
            "end_date": today,
        },
        "dashboard": {
            "url": effective.get("dashboard_url") or config.get("dashboard_url"),
            "group_id": effective.get("group_id"),
            "dashboard_id": effective.get("dashboard_id"),
            "widget_index": effective.get("widget_index", 0),
        },
        "saved_sources": get_saved_bi_sources(config),
        "output_dir": (config.get("output") or {}).get("dir", "./data"),
    }


@router.post("/bi/inspect")
def bi_inspect(body: BiInspectRequest):
    try:
        return inspect_dashboard(
            CONFIG_PATH,
            dashboard_url=body.dashboard_url,
            dashboard_id=body.dashboard_id,
            runtime_config=_td_satori_runtime(),
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取仪表盘失败: {exc}") from exc


@router.get("/bi/group-dashboards")
def bi_group_dashboards(group_id: int | None = None):
    try:
        return {
            "items": list_dashboard_group_items(
                CONFIG_PATH,
                group_id=group_id,
                runtime_config=_td_satori_runtime(),
            )
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取仪表盘组失败: {exc}") from exc


@router.get("/bi/sources")
def bi_list_sources():
    config = load_satori_config(CONFIG_PATH)
    return {"items": get_saved_bi_sources(config)}


@router.post("/bi/sources")
def bi_save_source(body: BiSourceSaveRequest):
    if not body.url.strip():
        raise HTTPException(status_code=400, detail="url 不能为空")
    try:
        items = save_bi_source(CONFIG_PATH, label=body.label.strip() or "未命名", url=body.url.strip())
        return {"items": items}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class BiSourceDeleteRequest(BaseModel):
    url: str


@router.delete("/bi/sources")
def bi_delete_source(body: BiSourceDeleteRequest):
    if not body.url.strip():
        raise HTTPException(status_code=400, detail="url 不能为空")
    try:
        items = delete_bi_source(CONFIG_PATH, url=body.url.strip())
        return {"items": items}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/settings")
def tools_settings():
    return {"ok": True, **public_row(TD_TABLE)}


@router.patch("/settings")
def patch_tools_settings(body: TdSettingsRequest):
    try:
        item = update_row(TD_TABLE, body.model_dump(exclude_unset=True))
        return {"ok": True, **item}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/bi/scrape")
def bi_scrape(body: BiScrapeRequest):
    runtime = _td_satori_runtime()
    try:
        start = date.fromisoformat(body.start_date)
        end = date.fromisoformat(body.end_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"日期格式错误: {exc}") from exc
    if start > end:
        raise HTTPException(status_code=400, detail="开始日期不能晚于结束日期")

    filters = build_filters(
        start_date=start,
        end_date=end,
        cycle=body.cycle,
        appcodes=body.appcodes or APPCODE_OPTIONS,
        copyright_values=body.copyright or ["ALL"],
    )
    target_columns = ["*"] if body.all_columns else body.target_columns
    try:
        df, path = run_scrape_with_filters(
            CONFIG_PATH,
            filters,
            persist=body.persist,
            dashboard_url=body.dashboard_url,
            dashboard_id=body.dashboard_id,
            widget_index=body.widget_index,
            target_columns=target_columns,
            filename_prefix=body.filename_prefix,
            runtime_config=runtime,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"BI 抓取失败: {exc}") from exc

    if df is None or (isinstance(df, pd.DataFrame) and df.empty):
        return {
            "ok": True,
            "empty": True,
            "path": str(path) if path else None,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "preview_count": 0,
            "message": "抓取完成，但没有数据",
        }

    result = _df_preview(df if isinstance(df, pd.DataFrame) else pd.DataFrame(df))
    result.update(
        {
            "ok": True,
            "empty": False,
            "path": str(path) if path else None,
            "filters": filters,
            "dashboard_id": body.dashboard_id,
            "widget_index": body.widget_index,
        }
    )
    return result


@router.get("/bi/files")
def bi_files(limit: int = Query(20, ge=1, le=100)):
    files = list_output_files(CONFIG_PATH, limit=limit)
    return {
        "items": [
            {
                "path": str(p),
                "name": p.name,
                "size": p.stat().st_size if p.exists() else 0,
                "mtime": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")
                if p.exists()
                else None,
            }
            for p in files
        ]
    }


@router.get("/feishu/meta")
def feishu_meta():
    config = load_feishu_root_config(CONFIG_PATH)
    try:
        feishu_cfg = get_feishu_config(config)
        safe_cfg = {
            "label": feishu_cfg.get("label"),
            "app_token": feishu_cfg.get("app_token"),
            "table_id": feishu_cfg.get("table_id"),
            "view_id": feishu_cfg.get("view_id"),
            "has_credentials": bool(feishu_cfg.get("app_id") and feishu_cfg.get("app_secret")),
        }
    except Exception as exc:
        safe_cfg = {"error": str(exc)}
    return {
        "config": safe_cfg,
        "saved_sources": get_saved_feishu_sources(config),
        "output_dir": ((config.get("feishu") or {}).get("output") or {}).get("dir", "./data/feishu"),
    }


@router.get("/feishu/fields")
def feishu_fields():
    try:
        return {"items": list_field_names(CONFIG_PATH)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"读取飞书字段失败: {exc}") from exc


@router.post("/feishu/scrape")
def feishu_scrape(body: FeishuScrapeRequest):
    _apply_td_feishu_runtime()
    try:
        df, path = scrape_bitable(CONFIG_PATH, persist=body.persist)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"飞书抓取失败: {exc}") from exc

    if df is None or df.empty:
        return {
            "ok": True,
            "empty": True,
            "path": str(path) if path else None,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "preview_count": 0,
            "message": "抓取完成，但没有数据",
        }

    result = _df_preview(df)
    result.update({"ok": True, "empty": False, "path": str(path) if path else None})
    return result
