"""BI 与飞书数据的分析模块。"""

from __future__ import annotations

from typing import Any

import pandas as pd

from backend.integrations.feishu_scraper.scraper import flatten_field_value

from .drama import analyze_drama_context, detect_drama_field, extract_record_fields, get_drama_name


def _normalize(value: Any) -> str:
    if value is None:
        return ""
    return str(flatten_field_value(value) if not isinstance(value, (str, int, float, bool)) else value).strip()


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and pd.isna(value):
        return True
    return _normalize(value) == ""


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if _is_empty(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def filter_bi_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """过滤 Total 行和无效优化师行。"""
    if df.empty:
        return df
    rows = []
    for _, row in df.iterrows():
        date_val = _normalize(row.get("日期", ""))
        optimizer = _normalize(row.get("优化师", ""))
        if date_val.lower() == "total":
            continue
        if not optimizer:
            continue
        rows.append(row)
    return pd.DataFrame(rows) if rows else pd.DataFrame(columns=df.columns)


def analyze_bi_data(df: pd.DataFrame) -> dict[str, Any]:
    """分析 Satori BI 数据，输出各优化师绩效摘要。"""
    clean = filter_bi_dataframe(df)
    if clean.empty:
        return {
            "optimizer_count": 0,
            "optimizers": [],
            "summary": "BI 数据中未找到有效优化师记录。",
        }

    grouped = clean.groupby("优化师", dropna=False)
    optimizers: list[dict[str, Any]] = []

    for name, group in grouped:
        optimizer = _normalize(name)
        if not optimizer:
            continue
        total_cost = sum(_safe_float(v) for v in group.get("消耗", []))
        total_revenue = sum(_safe_float(v) for v in group.get("首日收入", []))
        roi_values = [_safe_float(v) for v in group.get("ROI0", []) if not _is_empty(v)]
        gp_values = [_safe_float(v) for v in group.get("GP1", []) if not _is_empty(v)]
        avg_roi = sum(roi_values) / len(roi_values) if roi_values else 0.0
        avg_gp1 = sum(gp_values) / len(gp_values) if gp_values else 0.0
        composite = avg_roi * 0.6 + (1 if avg_gp1 > 0 else 0) * 0.2 + min(total_cost / 100000, 1) * 0.2

        optimizers.append(
            {
                "optimizer": optimizer,
                "row_count": len(group),
                "total_cost": round(total_cost, 2),
                "total_revenue": round(total_revenue, 2),
                "avg_roi": round(avg_roi, 4),
                "avg_gp1": round(avg_gp1, 2),
                "composite_score": round(composite, 4),
            }
        )

    optimizers.sort(key=lambda x: x["composite_score"], reverse=True)
    top = optimizers[0]["optimizer"] if optimizers else ""
    summary = (
        f"共分析 {len(optimizers)} 位优化师，"
        f"综合表现最佳：{top}。"
        if optimizers
        else "无有效优化师数据。"
    )

    return {
        "optimizer_count": len(optimizers),
        "optimizers": optimizers,
        "summary": summary,
    }


def analyze_feishu_assignments(
    records: list[dict[str, Any]],
    optimizer_field: str = "优化师",
    *,
    drama_field: str | None = None,
    field_names: list[str] | None = None,
) -> dict[str, Any]:
    """分析飞书表格中的剧目信息与优化师分配现状。"""
    if field_names and not drama_field:
        drama_field = detect_drama_field(field_names)

    filled: list[dict[str, Any]] = []
    empty: list[dict[str, Any]] = []
    workload: dict[str, int] = {}

    for record in records:
        record_id = record.get("record_id", "")
        raw_fields = record.get("fields", {})
        flat = extract_record_fields(raw_fields)
        optimizer_val = raw_fields.get(optimizer_field)
        flat_optimizer = _normalize(optimizer_val)
        drama = get_drama_name(raw_fields, drama_field) if drama_field else ""

        row_info = {
            "record_id": record_id,
            "fields": flat,
            "optimizer": flat_optimizer,
            "drama": drama,
        }

        if _is_empty(flat_optimizer):
            empty.append(row_info)
        else:
            filled.append(row_info)
            workload[flat_optimizer] = workload.get(flat_optimizer, 0) + 1

    drama_analysis = analyze_drama_context(
        records,
        drama_field=drama_field,
        optimizer_field=optimizer_field,
    )

    summary = (
        f"飞书表格共 {len(records)} 条记录："
        f"已分配 {len(filled)} 条，待分配 {len(empty)} 条。"
    )
    if drama_field:
        summary += f" 剧目字段：{drama_field}。"

    return {
        "total": len(records),
        "filled_count": len(filled),
        "empty_count": len(empty),
        "filled": filled,
        "empty": empty,
        "workload": [
            {"optimizer": k, "assigned_count": v}
            for k, v in sorted(workload.items(), key=lambda x: (-x[1], x[0]))
        ],
        "drama_field": drama_field,
        "drama_analysis": drama_analysis,
        "summary": summary,
    }
