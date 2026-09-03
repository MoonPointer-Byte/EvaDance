"""按优化师个人权重（BI 收入占比）分配剧目，不考虑剧目权重。"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from .analyzer import _normalize, _safe_float, filter_bi_dataframe
from .revenue_share import _largest_remainder_quota, _normalize_roas


def analyze_optimizer_weights(
    bi_df: pd.DataFrame,
    *,
    eligible_optimizers: list[str] | None = None,
    excluded_optimizers: list[str] | None = None,
    cost_field: str = "消耗",
    roas_field: str = "ROI0",
) -> dict[str, Any]:
    """计算各优化师权重：收入 = 消耗 × ROAS，权重 = 个人收入 / 总收入。"""
    clean = filter_bi_dataframe(bi_df)
    excluded = {_normalize(x) for x in (excluded_optimizers or []) if _normalize(x)}
    eligible = {_normalize(x) for x in (eligible_optimizers or []) if _normalize(x)}

    stats: dict[str, dict[str, float]] = {}
    for _, row in clean.iterrows():
        optimizer = _normalize(row.get("优化师", ""))
        if not optimizer or optimizer in excluded:
            continue
        if eligible and optimizer not in eligible:
            continue
        cost = _safe_float(row.get(cost_field))
        roas = _normalize_roas(row.get(roas_field))
        revenue = cost * roas
        if optimizer not in stats:
            stats[optimizer] = {"cost": 0.0, "revenue": 0.0}
        stats[optimizer]["cost"] += cost
        stats[optimizer]["revenue"] += revenue

    total_revenue = sum(s["revenue"] for s in stats.values())
    optimizers: list[dict[str, Any]] = []
    for name, s in sorted(stats.items(), key=lambda x: -x[1]["revenue"]):
        revenue = s["revenue"]
        cost = s["cost"]
        share = revenue / total_revenue if total_revenue > 0 else 0.0
        roas_pct = (revenue / cost * 100) if cost > 0 else 0.0
        optimizers.append({
            "optimizer": name,
            "cost": round(cost, 2),
            "roas_percent": round(roas_pct, 2),
            "revenue": round(revenue, 2),
            "share": round(share, 4),
            "share_percent": round(share * 100, 2),
        })

    summary = (
        f"按优化师权重：共 {len(optimizers)} 位优化师，"
        f"总收入 {total_revenue:,.2f}。"
        if optimizers
        else "未找到可用优化师权重数据。"
    )

    return {
        "rule": "优化师权重分配",
        "formula": "收入 = 消耗 × ROAS；优化师权重 = 个人收入 / 总收入",
        "total_revenue": round(total_revenue, 2),
        "optimizers": optimizers,
        "summary": summary,
    }


def assign_dramas_by_optimizer_weight(
    empty_rows: list[dict[str, Any]],
    weight_result: dict[str, Any],
    *,
    workload: dict[str, int] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按优化师权重分配剧目数量，不考虑剧目权重。"""
    optimizers = weight_result.get("optimizers", [])
    if not optimizers or not empty_rows:
        return [], []

    workload = workload or {}
    shares = [(o["optimizer"], o["share"]) for o in optimizers]
    quota_map = _largest_remainder_quota(len(empty_rows), shares)

    quotas = []
    for o in optimizers:
        name = o["optimizer"]
        target = quota_map.get(name, 0)
        quotas.append({
            "optimizer": name,
            "cost": o.get("cost", 0),
            "roas_percent": o.get("roas_percent", 0),
            "revenue": o.get("revenue", 0),
            "share_percent": o.get("share_percent", 0),
            "target_quota": target,
            "already_assigned": workload.get(name, 0),
            "remaining_quota": target,
        })

    remaining = {q["optimizer"]: q["target_quota"] for q in quotas}
    proposals: list[dict[str, Any]] = []

    for row in empty_rows:
        candidates = [q for q in quotas if remaining.get(q["optimizer"], 0) > 0]
        if not candidates:
            candidates = quotas

        chosen = max(
            candidates,
            key=lambda q: (
                remaining.get(q["optimizer"], 0),
                q["share_percent"],
                -workload.get(q["optimizer"], 0),
                q["optimizer"],
            ),
        )
        optimizer = chosen["optimizer"]
        share_pct = chosen["share_percent"]

        proposals.append({
            "record_id": row["record_id"],
            "drama": row.get("drama", ""),
            "group": "",
            "fields_snapshot": row.get("fields", {}),
            "suggested_optimizer": optimizer,
            "reason": (
                f"优化师权重 {share_pct}%（消耗 {chosen.get('cost', 0):,.2f}，"
                f"ROAS {chosen.get('roas_percent', 0)}%，"
                f"收入 {chosen.get('revenue', 0):,.2f}）"
            ),
            "basis": {
                "rule": weight_result.get("rule"),
                "formula": weight_result.get("formula"),
                "optimizer": optimizer,
                "share_percent": share_pct,
                "optimizer_stats": chosen,
            },
            "editable": True,
        })

        remaining[optimizer] = max(remaining.get(optimizer, 0) - 1, 0)
        workload[optimizer] = workload.get(optimizer, 0) + 1

    for q in quotas:
        q["remaining_quota"] = remaining.get(q["optimizer"], 0)

    return proposals, quotas
