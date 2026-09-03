"""将优化师分配结果写回飞书（基于分析依据驱动）。"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any

from backend.integrations.feishu_scraper.client import FeishuClient
from backend.integrations.feishu_scraper.scraper import DEFAULT_CONFIG_PATH, get_feishu_config
from backend.integrations.feishu_scraper.settings import load_config
from backend.integrations.feishu_scraper.writeback import build_field_type_map

from .field_basis import (
    AnalysisContext,
    build_analysis_context,
    build_record_writes,
    discover_field_bases,
    preview_record_writes,
)
from .field_rules import detect_assignment_date_field  # noqa: F401  向后兼容
from .session_storage import append_writeback_to_session

logger = logging.getLogger(__name__)


def _parse_date(value: date | str | None) -> str:
    if value is None:
        return date.today().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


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
    # 兼容旧 field_rules 配置
    legacy = assignment_cfg.get("field_rules", {}) or {}
    enabled = [name for name, rule in legacy.items() if rule.get("writable")]
    return {
        "enabled_fields": enabled,
        "empty_only": True,
        "field_bindings": {},
        "mention_optimizer": True,
    }


def _build_field_bases(
    fields_meta: list[dict[str, Any]],
    ctx: AnalysisContext,
    assignment_cfg: dict[str, Any],
    field_bases_override: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if field_bases_override:
        return field_bases_override
    prefs = _load_write_preferences(assignment_cfg)
    return discover_field_bases(
        fields_meta,
        ctx,
        enabled_fields=prefs.get("enabled_fields"),
        field_bindings=prefs.get("field_bindings"),
    )


def apply_optimizer_assignments(
    assignments: list[dict[str, str]],
    optimizer_field: str = "优化师",
    assignment_date_field: str | None = None,
    assignment_date: date | str | None = None,
    field_bases: list[dict[str, Any]] | None = None,
    analysis_context: dict[str, Any] | None = None,
    bi_period: dict[str, str] | None = None,
    config_path: str = DEFAULT_CONFIG_PATH,
) -> dict[str, Any]:
    """按分析依据写入飞书，并保存写入审计日志。"""
    if not assignments:
        return {"updated": 0, "skipped": 0, "errors": [], "message": "无分配任务"}

    config = load_config(config_path)
    assignment_cfg = config.get("assignment", {})
    feishu_cfg = get_feishu_config(config)
    client = FeishuClient(feishu_cfg["app_id"], feishu_cfg["app_secret"])
    fields_meta = client.list_fields(feishu_cfg["app_token"], feishu_cfg["table_id"])
    field_types = build_field_type_map(fields_meta)

    write_date = _parse_date(assignment_date)
    analysis_result = analysis_context or {
        "optimizer_field": optimizer_field,
        "bi_analysis": {"optimizers": []},
        "group_revenue": None,
        "optimizer_to_group": assignment_cfg.get("optimizer_to_group", {}),
        "strategy": assignment_cfg.get("strategy", "revenue_share"),
    }
    if assignment_date_field is None:
        field_names = [f.get("field_name", "") for f in fields_meta]
        assignment_date_field = detect_assignment_date_field(
            field_names,
            assignment_cfg.get("assignment_date_field"),
        )
    assignment_cfg = {
        **assignment_cfg,
        "optimizer_field": optimizer_field,
        "assignment_date_field": assignment_date_field,
    }

    ctx = build_analysis_context(
        analysis_result,
        bi_columns=analysis_result.get("bi_columns", []),
        bi_period=bi_period,
        assignment_date=write_date,
        assignment_cfg=assignment_cfg,
    )
    prefs = _load_write_preferences(assignment_cfg)
    bases = _build_field_bases(fields_meta, ctx, assignment_cfg, field_bases)

    existing = client.list_records(
        feishu_cfg["app_token"],
        feishu_cfg["table_id"],
        view_id=feishu_cfg.get("view_id"),
    )
    record_map = {r["record_id"]: r for r in existing}

    to_update: list[dict[str, Any]] = []
    skipped = 0
    errors: list[dict[str, str]] = []
    write_details: list[dict[str, Any]] = []

    for item in assignments:
        record_id = item.get("record_id", "")
        if not record_id:
            errors.append({"record_id": "", "error": "缺少 record_id"})
            continue

        record = record_map.get(record_id)
        if not record:
            errors.append({"record_id": record_id, "error": "记录不存在"})
            continue

        proposal = {
            "record_id": record_id,
            "optimizer": item.get("optimizer") or item.get("suggested_optimizer"),
            "suggested_optimizer": item.get("optimizer") or item.get("suggested_optimizer"),
            "group": item.get("group"),
            "group_members": item.get("group_members"),
            "drama": item.get("drama"),
            "reason": item.get("reason"),
        }

        payload, details, skip = build_record_writes(
            proposal,
            record.get("fields", {}),
            bases,
            field_types,
            ctx,
            empty_only=prefs.get("empty_only", True),
        )

        write_details.append({
            "record_id": record_id,
            "skip": skip,
            "fields": list(payload.keys()),
            "field_details": details,
        })

        if skip or not payload:
            skipped += 1
            continue

        to_update.append({"record_id": record_id, "fields": payload})

    updated_count = 0
    if to_update:
        updated = client.batch_update_records(
            feishu_cfg["app_token"],
            feishu_cfg["table_id"],
            to_update,
        )
        updated_count = len(updated)

    audit_info = _save_write_audit(
        config_path,
        {
            "timestamp": datetime.now().isoformat(),
            "assignment_date": write_date,
            "bi_period": bi_period,
            "field_bases": bases,
            "updated": updated_count,
            "skipped": skipped,
            "write_details": write_details,
            "errors": errors,
        },
        assignment_date=write_date,
        session_dir=(analysis_context or {}).get("archive_dir"),
    )

    return {
        "updated": updated_count,
        "skipped": skipped,
        "errors": errors,
        "write_details": write_details,
        "field_bases": bases,
        "audit_path": audit_info["audit_path"],
        "archive_label": audit_info["archive_label"],
        "archive_dir": audit_info["archive_dir"],
        "message": f"成功写入 {updated_count} 条，跳过 {skipped} 条",
    }


def preview_assignment_writes(
    assignments: list[dict[str, Any]],
    assignment_date: date | str | None = None,
    field_bases: list[dict[str, Any]] | None = None,
    analysis_context: dict[str, Any] | None = None,
    bi_period: dict[str, str] | None = None,
    config_path: str = DEFAULT_CONFIG_PATH,
) -> dict[str, Any]:
    config = load_config(config_path)
    assignment_cfg = config.get("assignment", {})
    feishu_cfg = get_feishu_config(config)
    client = FeishuClient(feishu_cfg["app_id"], feishu_cfg["app_secret"])
    fields_meta = client.list_fields(feishu_cfg["app_token"], feishu_cfg["table_id"])
    field_types = build_field_type_map(fields_meta)

    write_date = _parse_date(assignment_date)
    analysis_result = analysis_context or {
        "bi_analysis": {"optimizers": []},
        "group_revenue": None,
        "optimizer_to_group": assignment_cfg.get("optimizer_to_group", {}),
        "optimizer_field": assignment_cfg.get("optimizer_field", "优化师"),
        "strategy": assignment_cfg.get("strategy", "revenue_share"),
    }
    ctx = build_analysis_context(
        analysis_result,
        bi_columns=analysis_result.get("bi_columns", []),
        bi_period=bi_period,
        assignment_date=write_date,
        assignment_cfg=assignment_cfg,
    )
    prefs = _load_write_preferences(assignment_cfg)
    bases = _build_field_bases(fields_meta, ctx, assignment_cfg, field_bases)

    records = client.list_records(
        feishu_cfg["app_token"],
        feishu_cfg["table_id"],
        view_id=feishu_cfg.get("view_id"),
    )
    previews = preview_record_writes(
        assignments,
        records,
        bases,
        field_types,
        ctx,
        empty_only=prefs.get("empty_only", True),
    )
    return {
        "previews": previews,
        "field_bases": bases,
    }


def _save_write_audit(
    config_path: str,
    payload: dict[str, Any],
    *,
    assignment_date: str | None = None,
    session_dir: str | None = None,
) -> dict[str, str]:
    if session_dir:
        path = append_writeback_to_session(session_dir, payload)
        if path:
            return {
                "audit_path": path,
                "archive_label": "已更新记录信息.csv",
                "archive_dir": session_dir,
            }
    return {
        "audit_path": "",
        "archive_label": "",
        "archive_dir": session_dir or "",
    }
