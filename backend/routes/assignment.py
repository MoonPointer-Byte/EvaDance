"""优化师分配分析 API 路由"""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.assignment_agent.audit import save_assignment_run
from backend.assignment_agent.analyzer import analyze_feishu_assignments
from backend.assignment_agent.criteria import get_assignment_criteria
from backend.assignment_agent.drama import detect_drama_field
from backend.assignment_agent.feishu_filter import (
    detect_date_filter_field,
    detect_language_field,
    list_field_values,
)
from backend.assignment_agent.field_basis import (
    build_analysis_context,
    discover_field_bases,
)
from backend.assignment_agent.scheduler import propose_assignments
from backend.assignment_agent.writeback import (
    apply_optimizer_assignments,
    preview_assignment_writes,
)
from backend.integrations.feishu_scraper.client import FeishuClient
from backend.integrations.feishu_scraper.scraper import get_feishu_config, records_to_dataframe
from backend.integrations.feishu_scraper.settings import load_config, save_write_preferences
from backend.integrations.satori_scraper.config_manager import (
    build_filters,
    load_config as load_satori_config,
    read_filters_from_config,
    run_scrape_with_filters,
)
from backend.paths import CONFIG_PATH
from backend.services.cred_settings_store import (
    ensure_row,
    public_row,
    resolve_field,
    resolve_satori_runtime,
    update_row,
)

router = APIRouter()
AS_TABLE = "as_settings"


def _load_runtime_config() -> dict[str, Any]:
    """config.yaml + as_settings（DB 优先）。"""
    ensure_row(AS_TABLE)
    cfg = dict(load_config(CONFIG_PATH))
    feishu = dict(cfg.get("feishu") or {})
    app_id = resolve_field(AS_TABLE, "feishu_app_id")
    app_secret = resolve_field(AS_TABLE, "feishu_app_secret")
    bitable = resolve_field(AS_TABLE, "feishu_bitable_url")
    if app_id:
        feishu["app_id"] = app_id
    if app_secret:
        feishu["app_secret"] = app_secret
    if bitable:
        feishu["bitable_url"] = bitable
    cfg["feishu"] = feishu
    return cfg


class UpdateAsSettingsRequest(BaseModel):
    satori_base_url: str | None = None
    satori_email: str | None = None
    satori_password: str | None = None
    satori_session_cookie: str | None = None
    satori_dashboard_url: str | None = None
    feishu_app_id: str | None = None
    feishu_app_secret: str | None = None
    feishu_bitable_url: str | None = None


class AnalyzeRequest(BaseModel):
    optimizer_field: str = "优化师"
    drama_field: str | None = None
    strategy: str = "optimizer_weight"
    previous_start_date: str | None = None
    previous_end_date: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    cycle: str = "累计"
    appcodes: list[str] | None = None
    satori_data: list[dict[str, Any]] | None = None
    manual_overrides: dict[str, str] | None = None
    assignment_date: str | None = None
    language: str | None = None
    language_field: str | None = None


class ApplyRequest(BaseModel):
    optimizer_field: str = "优化师"
    assignment_date_field: str | None = None
    assignment_date: str | None = None
    field_bases: list[dict[str, Any]] | None = None
    analysis_context: dict[str, Any] | None = None
    bi_period: dict[str, str] | None = None
    assignments: list[dict[str, Any]] = Field(
        ...,
        description="[{record_id, optimizer, group?, group_members?, drama?, reason?}, ...]",
    )


class WritePreferencesSaveRequest(BaseModel):
    enabled_fields: list[str] | None = None
    empty_only: bool | None = None
    optimizer_field: str | None = None
    assignment_date_field: str | None = None
    mention_optimizer: bool | None = None


class PreviewWriteRequest(BaseModel):
    assignment_date: str | None = None
    field_bases: list[dict[str, Any]] | None = None
    analysis_context: dict[str, Any] | None = None
    bi_period: dict[str, str] | None = None
    assignments: list[dict[str, Any]] = Field(default_factory=list)


def _get_assignment_cfg() -> dict[str, Any]:
    return _load_runtime_config().get("assignment", {})


def _load_write_preferences(assignment_cfg: dict[str, Any]) -> dict[str, Any]:
    prefs = assignment_cfg.get("write_preferences", {})
    if prefs:
        return {
            **prefs,
            "mention_optimizer": bool(prefs.get("mention_optimizer", True)),
            "empty_only": bool(prefs.get("empty_only", True)),
            "enabled_fields": list(prefs.get("enabled_fields") or []),
            "field_bindings": dict(prefs.get("field_bindings") or {}),
        }
    legacy = assignment_cfg.get("field_rules", {}) or {}
    return {
        "enabled_fields": [n for n, r in legacy.items() if r.get("writable")],
        "empty_only": True,
        "field_bindings": {},
        "mention_optimizer": True,
    }


def _get_feishu_fields_meta() -> list[dict[str, Any]]:
    config = _load_runtime_config()
    feishu_cfg = get_feishu_config(config)
    client = FeishuClient(feishu_cfg["app_id"], feishu_cfg["app_secret"])
    return client.list_fields(feishu_cfg["app_token"], feishu_cfg["table_id"])


def _get_feishu_context() -> tuple[list[dict[str, Any]], list[str]]:
    config = _load_runtime_config()
    feishu_cfg = get_feishu_config(config)
    client = FeishuClient(feishu_cfg["app_id"], feishu_cfg["app_secret"])
    records = client.list_records(
        feishu_cfg["app_token"],
        feishu_cfg["table_id"],
        view_id=feishu_cfg.get("view_id"),
    )
    fields = client.list_fields(feishu_cfg["app_token"], feishu_cfg["table_id"])
    field_names = [f.get("field_name", "") for f in fields if f.get("field_name")]
    return records, field_names


def _scrape_satori_for_period(
    start: date,
    end: date,
    cycle: str,
    appcodes: list[str] | None,
) -> pd.DataFrame:
    ensure_row(AS_TABLE)
    runtime = resolve_satori_runtime(AS_TABLE)
    filters = build_filters(
        start_date=start,
        end_date=end,
        cycle=cycle,
        appcodes=appcodes,
    )
    df, _ = run_scrape_with_filters(
        CONFIG_PATH,
        filters,
        runtime_config=runtime.as_config(),
    )
    return df


def _scrape_previous_period_bi(req: AnalyzeRequest) -> tuple[pd.DataFrame, dict[str, str]]:
    config = load_satori_config(CONFIG_PATH)
    filters_cfg = read_filters_from_config(config)
    appcodes = req.appcodes or filters_cfg.get("appcodes")
    cycle = req.cycle or filters_cfg.get("cycle", "累计")

    if req.satori_data:
        df = pd.DataFrame(req.satori_data)
        bi_period = {
            "start": req.previous_start_date or req.start_date or "",
            "end": req.previous_end_date or req.end_date or "",
        }
        return df, bi_period

    prev_start = req.previous_start_date or req.start_date
    prev_end = req.previous_end_date or req.end_date

    if prev_start and prev_end:
        return _scrape_satori_for_period(
            date.fromisoformat(prev_start),
            date.fromisoformat(prev_end),
            cycle,
            appcodes,
        ), {"start": prev_start, "end": prev_end}

    start = filters_cfg["start_date"]
    end = filters_cfg["end_date"]
    return _scrape_satori_for_period(start, end, cycle, appcodes), {
        "start": start.isoformat(),
        "end": end.isoformat(),
    }


def _attach_field_bases(
    result: dict[str, Any],
    fields_meta: list[dict[str, Any]],
    assignment_cfg: dict[str, Any],
    bi_period: dict[str, str],
    assignment_date: str | None = None,
) -> dict[str, Any]:
    prefs = _load_write_preferences(assignment_cfg)
    assignment_cfg = {
        **assignment_cfg,
        "optimizer_field": result.get("optimizer_field") or assignment_cfg.get("optimizer_field", "优化师"),
        "drama_field": result.get("drama_field") or assignment_cfg.get("drama_field"),
        "assignment_date_field": detect_date_filter_field(
            [f.get("field_name", "") for f in fields_meta],
            assignment_cfg.get("assignment_date_field"),
        ),
    }
    ctx = build_analysis_context(
        {**result, "bi_columns": list(result.get("bi_columns", []))},
        bi_columns=result.get("bi_columns", []),
        bi_period=bi_period,
        assignment_date=assignment_date or date.today().isoformat(),
        assignment_cfg=assignment_cfg,
    )
    field_bases = discover_field_bases(
        fields_meta,
        ctx,
        enabled_fields=prefs.get("enabled_fields"),
        field_bindings=prefs.get("field_bindings"),
    )
    result["field_bases"] = field_bases
    result["write_preferences"] = prefs
    result["bi_period"] = bi_period
    result["analysis_context"] = {
        "bi_analysis": result.get("bi_analysis"),
        "group_revenue": result.get("group_revenue"),
        "optimizer_weights": result.get("optimizer_weights"),
        "optimizer_to_group": result.get("optimizer_to_group"),
        "optimizer_mappings": result.get("optimizer_mappings"),
        "optimizer_field": result.get("optimizer_field"),
        "drama_field": result.get("drama_field"),
        "strategy": result.get("strategy"),
        "bi_columns": result.get("bi_columns", []),
        "feishu_filter": result.get("feishu_filter"),
        "language_field": result.get("language_field"),
        "assignment_date_field": assignment_cfg.get("assignment_date_field"),
        "archive_dir": result.get("audit_paths", {}).get("archive_dir"),
        "session_folder": result.get("audit_paths", {}).get("session_folder"),
        "mention_optimizer": prefs.get("mention_optimizer", True),
    }
    return result


@router.get("/filter-options")
def get_filter_options():
    """获取飞书分配筛选可选值：分配日期、语种。"""
    try:
        assignment = _get_assignment_cfg()
        records, field_names = _get_feishu_context()
        assignment_date_field = detect_date_filter_field(
            field_names,
            assignment.get("assignment_date_field"),
        )
        language_field = detect_language_field(
            field_names,
            assignment.get("language_field"),
        )
        return {
            "assignment_date_field": assignment_date_field,
            "language_field": language_field,
            "assignment_dates": list_field_values(records, assignment_date_field, limit=100),
            "languages": list_field_values(records, language_field, limit=100),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/criteria")
def assignment_criteria():
    return get_assignment_criteria()


@router.get("/settings")
def get_as_settings():
    return {"ok": True, **public_row(AS_TABLE)}


@router.patch("/settings")
def patch_as_settings(body: UpdateAsSettingsRequest):
    try:
        item = update_row(AS_TABLE, body.model_dump(exclude_unset=True))
        return {"ok": True, **item}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/config")
def get_assignment_config():
    config = _load_runtime_config()
    assignment = config.get("assignment", {})
    fields = _get_feishu_fields_meta()
    field_names = [f.get("field_name", "") for f in fields if f.get("field_name")]
    configured_drama = assignment.get("drama_field")
    drama_field = detect_drama_field(field_names, configured_drama)
    configured_date = assignment.get("assignment_date_field")
    assignment_date_field = detect_date_filter_field(field_names, configured_date)
    language_field = detect_language_field(field_names, assignment.get("language_field"))
    prefs = _load_write_preferences(assignment)
    bi_filters_raw = read_filters_from_config(config)
    bi_filters = {
        "cycle": bi_filters_raw.get("cycle", "累计"),
        "appcodes": bi_filters_raw.get("appcodes", []),
        "copyright": bi_filters_raw.get("copyright", ["ALL"]),
        "start_date": (
            bi_filters_raw["start_date"].isoformat()
            if hasattr(bi_filters_raw.get("start_date"), "isoformat")
            else str(bi_filters_raw.get("start_date", ""))
        ),
        "end_date": (
            bi_filters_raw["end_date"].isoformat()
            if hasattr(bi_filters_raw.get("end_date"), "isoformat")
            else str(bi_filters_raw.get("end_date", ""))
        ),
    }
    return {
        "optimizer_field": assignment.get("optimizer_field", "优化师"),
        "drama_field": drama_field,
        "configured_drama_field": configured_drama,
        "assignment_date_field": assignment_date_field,
        "configured_assignment_date_field": configured_date,
        "language_field": language_field,
        "strategy": assignment.get("strategy", "optimizer_weight"),
        "revenue_field": assignment.get("revenue_field", "首日收入"),
        "groups": assignment.get("groups", {}),
        "optimizer_to_group": assignment.get("optimizer_to_group", {}),
        "write_preferences": prefs,
        "feishu_fields": [
            {"field_name": f.get("field_name", ""), "type": f.get("type")}
            for f in fields
        ],
        "bi_filters": bi_filters,
        "settings": public_row(AS_TABLE),
    }


@router.get("/write-preferences")
def get_write_preferences():
    """获取已保存的写入偏好（需先执行分析才能获得字段依据）。"""
    try:
        assignment = _get_assignment_cfg()
        fields = _get_feishu_fields_meta()
        return {
            "write_preferences": _load_write_preferences(assignment),
            "feishu_fields": fields,
            "message": "执行分析后，系统将根据 BI 结果推导各字段填写依据",
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/write-preferences")
def save_write_preferences_route(req: WritePreferencesSaveRequest):
    """保存用户启用的可写字段（仅限有分析依据的字段）。"""
    try:
        save_write_preferences(
            CONFIG_PATH,
            enabled_fields=req.enabled_fields,
            empty_only=req.empty_only,
            optimizer_field=req.optimizer_field,
            assignment_date_field=req.assignment_date_field,
            mention_optimizer=req.mention_optimizer,
        )
        return {"ok": True, "message": "写入偏好已保存"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/preview-write")
def preview_write(req: PreviewWriteRequest):
    try:
        write_date = req.assignment_date or date.today().isoformat()
        return preview_assignment_writes(
            req.assignments,
            assignment_date=write_date,
            field_bases=req.field_bases,
            analysis_context=req.analysis_context,
            bi_period=req.bi_period,
            config_path=CONFIG_PATH,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _run_analysis(
    req: AnalyzeRequest,
    bi_df: pd.DataFrame,
    bi_period: dict[str, str],
) -> dict[str, Any]:
    assignment_cfg = _get_assignment_cfg()
    feishu_records, field_names = _get_feishu_context()
    fields_meta = _get_feishu_fields_meta()
    feishu_df = records_to_dataframe(feishu_records, fields_meta)
    assignment_date_field = detect_date_filter_field(
        field_names,
        assignment_cfg.get("assignment_date_field"),
    )
    language_field = req.language_field or detect_language_field(
        field_names,
        assignment_cfg.get("language_field"),
    )
    result = propose_assignments(
        bi_df,
        feishu_records,
        optimizer_field=req.optimizer_field or assignment_cfg.get("optimizer_field", "优化师"),
        drama_field=req.drama_field or assignment_cfg.get("drama_field"),
        field_names=field_names,
        strategy=req.strategy or assignment_cfg.get("strategy", "optimizer_weight"),
        manual_overrides=req.manual_overrides,
        optimizer_to_group=assignment_cfg.get("optimizer_to_group"),
        groups_config=assignment_cfg.get("groups"),
        excluded_optimizers=assignment_cfg.get("excluded_optimizers"),
        revenue_mode=assignment_cfg.get("revenue_mode", "cost_times_roas"),
        cost_field=assignment_cfg.get("cost_field", "消耗"),
        roas_field=assignment_cfg.get("roas_field", "ROI0"),
        revenue_field=assignment_cfg.get("revenue_field", "首日收入"),
        assignment_date_field=assignment_date_field,
        assignment_date=req.assignment_date,
        language_field=language_field,
        language=req.language,
        config_path=CONFIG_PATH,
    )
    result["bi_rows"] = len(bi_df)
    result["feishu_rows"] = len(feishu_records)
    result["bi_columns"] = list(bi_df.columns) if not bi_df.empty else []
    audit_paths = save_assignment_run(
        result,
        bi_df=bi_df,
        feishu_df=feishu_df,
        bi_period=bi_period,
        assignment_cfg=assignment_cfg,
        assignment_date=req.assignment_date,
        config_path=CONFIG_PATH,
    )
    result["audit_paths"] = audit_paths
    return _attach_field_bases(
        result,
        fields_meta,
        assignment_cfg,
        bi_period,
        assignment_date=req.assignment_date,
    )


@router.post("/analyze")
def analyze(req: AnalyzeRequest):
    try:
        bi_df, bi_period = _scrape_previous_period_bi(req)
        return _run_analysis(req, bi_df, bi_period)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/analyze-only")
def analyze_only(req: AnalyzeRequest):
    try:
        if not req.satori_data:
            raise HTTPException(status_code=400, detail="请提供 satori_data")
        bi_df = pd.DataFrame(req.satori_data)
        bi_period = {
            "start": req.previous_start_date or req.start_date or "",
            "end": req.previous_end_date or req.end_date or "",
        }
        return _run_analysis(req, bi_df, bi_period)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/status")
def assignment_status():
    try:
        records, field_names = _get_feishu_context()
        assignment_cfg = _get_assignment_cfg()
        optimizer_field = assignment_cfg.get("optimizer_field", "优化师")
        drama_field = detect_drama_field(field_names, assignment_cfg.get("drama_field"))
        feishu_cfg = get_feishu_config(_load_runtime_config())
        client = FeishuClient(feishu_cfg["app_id"], feishu_cfg["app_secret"])
        fields_meta = client.list_fields(feishu_cfg["app_token"], feishu_cfg["table_id"])
        df = records_to_dataframe(records, fields_meta)
        analysis = analyze_feishu_assignments(
            records,
            optimizer_field,
            drama_field=drama_field,
            field_names=field_names,
        )
        return {
            "optimizer_field": optimizer_field,
            "drama_field": drama_field,
            "analysis": analysis,
            "drama_analysis": analysis.get("drama_analysis"),
            "preview": df.fillna("").head(20).to_dict(orient="records"),
            "columns": list(df.columns),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/apply")
def apply(req: ApplyRequest):
    try:
        assignment_cfg = _get_assignment_cfg()
        _, field_names = _get_feishu_context()
        date_field = (
            req.assignment_date_field
            or detect_date_filter_field(
                field_names,
                assignment_cfg.get("assignment_date_field"),
            )
        )
        write_date = req.assignment_date or date.today().isoformat()
        result = apply_optimizer_assignments(
            req.assignments,
            optimizer_field=req.optimizer_field,
            assignment_date_field=date_field,
            assignment_date=write_date,
            field_bases=req.field_bases,
            analysis_context=req.analysis_context,
            bi_period=req.bi_period,
            config_path=CONFIG_PATH,
        )
        return result
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
