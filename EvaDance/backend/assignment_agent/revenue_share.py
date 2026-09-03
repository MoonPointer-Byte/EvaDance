"""按上一周期各组收入占比分配剧目。"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from .analyzer import _normalize, _safe_float, filter_bi_dataframe


def _normalize_roas(value: Any) -> float:
    """将 ROI0/ROAS 规范化为比率（0.8478 表示 84.78%）。"""
    v = _safe_float(value)
    if v <= 0:
        return 0.0
    if v > 1.5:
        return v / 100.0
    return v


def resolve_optimizer_groups(
    optimizers: list[str],
    optimizer_to_group: dict[str, str] | None = None,
    groups_config: dict[str, list[str]] | None = None,
) -> dict[str, str]:
    """
    返回 {优化师: 组名} 映射。
    优先使用 optimizer_to_group，其次 groups_config，否则每位优化师自成一组。
    """
    mapping: dict[str, str] = {}

    if optimizer_to_group:
        for opt in optimizers:
            group = optimizer_to_group.get(opt)
            if group:
                mapping[opt] = group

    if groups_config:
        for group_name, members in groups_config.items():
            for member in members:
                member = _normalize(member)
                if member:
                    mapping[member] = group_name

    for opt in optimizers:
        if opt not in mapping:
            mapping[opt] = opt

    return mapping


def _group_order(groups_config: dict[str, list[str]] | None, group_names: list[str]) -> list[str]:
    if groups_config:
        ordered = [g for g in groups_config if g in group_names]
        extras = sorted(g for g in group_names if g not in ordered)
        return ordered + extras
    return sorted(group_names)


def analyze_group_revenue(
    bi_df: pd.DataFrame,
    *,
    optimizer_to_group: dict[str, str],
    groups_config: dict[str, list[str]] | None = None,
    excluded_optimizers: list[str] | None = None,
    revenue_mode: str = "cost_times_roas",
    cost_field: str = "消耗",
    roas_field: str = "ROI0",
    revenue_field: str = "首日收入",
) -> dict[str, Any]:
    """
    按 TTminis 规则计算各组收入占比：
    收入 = Σ(优化师消耗 × ROAS)，组 ROAS = 组收入 / 组消耗。
    """
    clean = filter_bi_dataframe(bi_df)
    excluded = {_normalize(x) for x in (excluded_optimizers or []) if _normalize(x)}

    grouped_members: set[str] = set()
    if groups_config:
        for members in groups_config.values():
            grouped_members.update(_normalize(m) for m in members if _normalize(m))

    if clean.empty:
        return {
            "total_revenue": 0.0,
            "total_cost": 0.0,
            "groups": [],
            "optimizer_to_group": optimizer_to_group,
            "rule": "0824周: 收入占比分配",
            "formula": "收入 = 消耗 × ROAS（ROI0）",
            "summary": "上一周期 BI 数据为空，无法计算收入占比。",
        }

    if revenue_mode == "cost_times_roas" and cost_field not in clean.columns:
        return {
            "total_revenue": 0.0,
            "total_cost": 0.0,
            "groups": [],
            "optimizer_to_group": optimizer_to_group,
            "rule": "0824周: 收入占比分配",
            "formula": "收入 = 消耗 × ROAS（ROI0）",
            "summary": f"BI 数据中缺少消耗字段「{cost_field}」。",
        }

    if revenue_mode == "cost_times_roas" and roas_field not in clean.columns:
        return {
            "total_revenue": 0.0,
            "total_cost": 0.0,
            "groups": [],
            "optimizer_to_group": optimizer_to_group,
            "rule": "0824周: 收入占比分配",
            "formula": "收入 = 消耗 × ROAS（ROI0）",
            "summary": f"BI 数据中缺少 ROAS 字段「{roas_field}」。",
        }

    group_revenue: dict[str, float] = {}
    group_cost: dict[str, float] = {}
    group_members: dict[str, set[str]] = {}
    optimizer_stats: dict[str, dict[str, float]] = {}

    for _, row in clean.iterrows():
        optimizer = _normalize(row.get("优化师", ""))
        if not optimizer or optimizer in excluded:
            continue
        if grouped_members and optimizer not in grouped_members:
            continue

        group = optimizer_to_group.get(optimizer, optimizer)
        if groups_config and optimizer not in grouped_members:
            continue

        if revenue_mode == "cost_times_roas":
            cost = _safe_float(row.get(cost_field))
            roas = _normalize_roas(row.get(roas_field))
            revenue = cost * roas
        else:
            cost = _safe_float(row.get(cost_field)) if cost_field in clean.columns else 0.0
            revenue = _safe_float(row.get(revenue_field))
            roas = revenue / cost if cost > 0 else 0.0

        if optimizer not in optimizer_stats:
            optimizer_stats[optimizer] = {"cost": 0.0, "revenue": 0.0, "roas_weighted": 0.0}
        optimizer_stats[optimizer]["cost"] += cost
        optimizer_stats[optimizer]["revenue"] += revenue

        group_revenue[group] = group_revenue.get(group, 0.0) + revenue
        group_cost[group] = group_cost.get(group, 0.0) + cost
        group_members.setdefault(group, set()).add(optimizer)

    for opt, stats in optimizer_stats.items():
        stats["roas"] = stats["revenue"] / stats["cost"] if stats["cost"] > 0 else 0.0

    total_revenue = sum(group_revenue.values())
    total_cost = sum(group_cost.values())
    groups: list[dict[str, Any]] = []

    group_names = _group_order(groups_config, list(group_revenue.keys()))
    for group_name in group_names:
        revenue = group_revenue.get(group_name, 0.0)
        cost = group_cost.get(group_name, 0.0)
        share = revenue / total_revenue if total_revenue > 0 else 0.0
        roas_pct = (revenue / cost * 100) if cost > 0 else 0.0
        members = sorted(group_members.get(group_name, set()))
        groups.append(
            {
                "group": group_name,
                "cost": round(cost, 2),
                "roas_percent": round(roas_pct, 2),
                "revenue": round(revenue, 2),
                "share": round(share, 4),
                "share_percent": round(share * 100, 2),
                "share_percent_rounded": round(share * 100),
                "members": members,
                "member_details": [
                    {
                        "optimizer": m,
                        "cost": round(optimizer_stats.get(m, {}).get("cost", 0.0), 2),
                        "roas": round(optimizer_stats.get(m, {}).get("roas", 0.0), 4),
                        "roas_percent": round(optimizer_stats.get(m, {}).get("roas", 0.0) * 100, 2),
                        "revenue": round(optimizer_stats.get(m, {}).get("revenue", 0.0), 2),
                    }
                    for m in members
                ],
            }
        )

    if total_revenue > 0 and groups:
        top = groups[0]["group"]
        summary = (
            f"按规则「消耗×ROAS→收入占比」：上一周期总收入 {total_revenue:,.2f}，"
            f"总消耗 {total_cost:,.2f}，共 {len(groups)} 个组，"
            f"收入最高：{top}（{groups[0]['share_percent']}%）。"
        )
    elif groups_config and not groups:
        summary = "已配置分组，但 BI 数据中未找到组内优化师记录，请检查分组与 BI 周期。"
    else:
        summary = "上一周期各组收入均为 0，将按均分策略分配剧目。"

    return {
        "total_revenue": round(total_revenue, 2),
        "total_cost": round(total_cost, 2),
        "total_roas_percent": round(total_revenue / total_cost * 100, 2) if total_cost > 0 else 0.0,
        "revenue_mode": revenue_mode,
        "cost_field": cost_field,
        "roas_field": roas_field,
        "revenue_field": revenue_field,
        "rule": "0824周: 收入占比分配",
        "formula": "收入 = 消耗 × ROAS（ROI0）",
        "groups": groups,
        "optimizer_to_group": optimizer_to_group,
        "excluded_optimizers": sorted(excluded),
        "summary": summary,
    }


def _largest_remainder_quota(total: int, shares: list[tuple[str, float]]) -> dict[str, int]:
    """最大余数法：按占比分配整数配额。"""
    if total <= 0 or not shares:
        return {name: 0 for name, _ in shares}

    if sum(s for _, s in shares) <= 0:
        base, rem = divmod(total, len(shares))
        quota = {name: base for name, _ in shares}
        for i, (name, _) in enumerate(shares):
            if i < rem:
                quota[name] += 1
        return quota

    raw = [(name, total * share) for name, share in shares]
    quota = {name: math.floor(value) for name, value in raw}
    assigned = sum(quota.values())
    remainders = sorted(
        ((name, value - math.floor(value)) for name, value in raw),
        key=lambda x: (-x[1], x[0]),
    )
    for i in range(total - assigned):
        quota[remainders[i % len(remainders)][0]] += 1
    return quota


def build_group_quotas(
    group_revenue: dict[str, Any],
    unassigned_count: int,
    current_group_assigned: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """根据收入占比计算本周期各组应分配剧目数量。"""
    groups = group_revenue.get("groups", [])
    if not groups:
        return []

    shares = [(g["group"], g["share"]) for g in groups]
    quota_map = _largest_remainder_quota(unassigned_count, shares)
    current_group_assigned = current_group_assigned or {}

    result = []
    for g in groups:
        group_name = g["group"]
        target = quota_map.get(group_name, 0)
        already = current_group_assigned.get(group_name, 0)
        result.append(
            {
                "group": group_name,
                "cost": g.get("cost", 0),
                "roas_percent": g.get("roas_percent", 0),
                "revenue": g["revenue"],
                "share_percent": g["share_percent"],
                "target_quota": target,
                "already_assigned": already,
                "remaining_quota": max(target - already, 0),
                "members": g["members"],
            }
        )
    return result


def pick_optimizer_in_group(
    group_name: str,
    members: list[str],
    workload: dict[str, int],
) -> tuple[str, str]:
    """在组内选择当前负载最低的优化师。"""
    if not members:
        return "", "组内无可用优化师"
    sorted_members = sorted(members, key=lambda m: (workload.get(m, 0), m))
    chosen = sorted_members[0]
    load = workload.get(chosen, 0)
    return chosen, f"组「{group_name}」按收入占比分配，组内选负载最低（{load} 项）的 {chosen}"


def assign_dramas_by_revenue_share(
    empty_rows: list[dict[str, Any]],
    group_revenue: dict[str, Any],
    optimizer_to_group: dict[str, str],
    workload: dict[str, int],
    *,
    current_group_assigned: dict[str, int] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按各组收入占比分配待上架剧目。"""
    groups = group_revenue.get("groups", [])
    if not groups:
        return [], []

    group_members = {g["group"]: g["members"] for g in groups}
    quotas = build_group_quotas(
        group_revenue,
        len(empty_rows),
        current_group_assigned=current_group_assigned,
    )
    remaining = {q["group"]: q["target_quota"] for q in quotas}
    group_load = dict(current_group_assigned or {})

    proposals: list[dict[str, Any]] = []
    local_workload = dict(workload)

    for row in empty_rows:
        record_id = row["record_id"]
        drama = row.get("drama", "")

        candidate_groups = [g for g in quotas if remaining.get(g["group"], 0) > 0]
        if not candidate_groups:
            candidate_groups = quotas

        chosen_group = max(
            candidate_groups,
            key=lambda g: (
                remaining.get(g["group"], 0),
                g["share_percent"],
                -group_load.get(g["group"], 0),
                g["group"],
            ),
        )
        group_name = chosen_group["group"]
        members = group_members.get(group_name, [])
        optimizer, pick_reason = pick_optimizer_in_group(group_name, members, local_workload)

        if not optimizer:
            continue

        share_pct = chosen_group["share_percent"]
        group_detail = next((g for g in groups if g["group"] == group_name), {})
        proposals.append(
            {
                "record_id": record_id,
                "drama": drama,
                "group": group_name,
                "group_members": members,
                "fields_snapshot": row.get("fields", {}),
                "suggested_optimizer": optimizer,
                "reason": (
                    f"0824规则·组收入占比 {share_pct}%"
                    f"（组消耗 {group_detail.get('cost', 0):,.2f}，"
                    f"ROAS {group_detail.get('roas_percent', 0)}%，"
                    f"组收入 {group_detail.get('revenue', 0):,.2f}）；{pick_reason}"
                    f"；回填优化师栏将 @ 全组成员（{len(members)} 人）"
                ),
                "basis": {
                    "rule": group_revenue.get("rule"),
                    "formula": group_revenue.get("formula"),
                    "group": group_name,
                    "share_percent": share_pct,
                    "group_cost": group_detail.get("cost"),
                    "group_roas_percent": group_detail.get("roas_percent"),
                    "group_revenue": group_detail.get("revenue"),
                    "member_details": group_detail.get("member_details", []),
                },
                "editable": True,
            }
        )

        remaining[group_name] = max(remaining.get(group_name, 0) - 1, 0)
        group_load[group_name] = group_load.get(group_name, 0) + 1
        local_workload[optimizer] = local_workload.get(optimizer, 0) + 1

    return proposals, quotas
