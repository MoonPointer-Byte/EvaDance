"""优化师自动分配调度逻辑。"""

from __future__ import annotations

from typing import Any

import pandas as pd

from .analyzer import analyze_bi_data, analyze_feishu_assignments
from .drama import detect_drama_field, get_drama_name
from .feishu_filter import filter_records_for_assignment
from .optimizer_mapping import apply_mappings_to_proposals, load_optimizer_mappings
from .optimizer_weight import analyze_optimizer_weights, assign_dramas_by_optimizer_weight
from .revenue_share import (
    analyze_group_revenue,
    assign_dramas_by_revenue_share,
    build_group_quotas,
    resolve_optimizer_groups,
)


def _normalize(value: Any) -> str:
    return str(value or "").strip()


def _count_group_assigned(
    filled_rows: list[dict[str, Any]],
    optimizer_to_group: dict[str, str],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in filled_rows:
        optimizer = row.get("optimizer", "")
        if not optimizer:
            continue
        group = optimizer_to_group.get(optimizer, optimizer)
        counts[group] = counts.get(group, 0) + 1
    return counts


def _group_member_set(groups_config: dict[str, list[str]] | None) -> set[str]:
    if not groups_config:
        return set()
    members: set[str] = set()
    for group_members in groups_config.values():
        for m in group_members:
            name = _normalize(m)
            if name:
                members.add(name)
    return members


def _build_empty_rows_from_records(
    records: list[dict[str, Any]],
    *,
    optimizer_field: str,
    drama_field: str | None,
) -> list[dict[str, Any]]:
    rows = []
    for record in records:
        fields = record.get("fields", {})
        rows.append({
            "record_id": record.get("record_id", ""),
            "fields": {k: _normalize(v) for k, v in fields.items()},
            "optimizer": "",
            "drama": get_drama_name(fields, drama_field) if drama_field else "",
        })
    return rows


def propose_assignments(
    bi_df: pd.DataFrame,
    feishu_records: list[dict[str, Any]],
    *,
    optimizer_field: str = "优化师",
    drama_field: str | None = None,
    field_names: list[str] | None = None,
    strategy: str = "optimizer_weight",
    manual_overrides: dict[str, str] | None = None,
    optimizer_to_group: dict[str, str] | None = None,
    groups_config: dict[str, list[str]] | None = None,
    excluded_optimizers: list[str] | None = None,
    revenue_mode: str = "cost_times_roas",
    cost_field: str = "消耗",
    roas_field: str = "ROI0",
    revenue_field: str = "首日收入",
    assignment_date_field: str | None = None,
    assignment_date: str | None = None,
    language_field: str | None = None,
    language: str | None = None,
    optimizer_mappings: dict[str, dict[str, str]] | None = None,
    config_path: str = "config.yaml",
) -> dict[str, Any]:
    """分配调度：支持组收入占比 / 优化师权重，飞书筛选待分配剧目。"""
    if field_names and not drama_field:
        drama_field = detect_drama_field(field_names)

    mappings = optimizer_mappings if optimizer_mappings is not None else load_optimizer_mappings(config_path)

    bi_analysis = analyze_bi_data(bi_df)
    feishu_analysis = analyze_feishu_assignments(
        feishu_records,
        optimizer_field,
        drama_field=drama_field,
        field_names=field_names,
    )
    drama_analysis = feishu_analysis.get("drama_analysis", {})

    filtered_records, filter_stats = filter_records_for_assignment(
        feishu_records,
        optimizer_field=optimizer_field,
        assignment_date_field=assignment_date_field,
        assignment_date=assignment_date,
        language_field=language_field,
        language=language,
    )
    candidate_rows = _build_empty_rows_from_records(
        filtered_records,
        optimizer_field=optimizer_field,
        drama_field=drama_field,
    )
    candidate_rows.sort(key=lambda r: r.get("record_id", ""))

    bi_optimizers = [o["optimizer"] for o in bi_analysis["optimizers"]]
    group_members = _group_member_set(groups_config)
    if group_members:
        bi_optimizers = [o for o in bi_optimizers if o in group_members]

    if not bi_optimizers:
        return {
            "bi_analysis": bi_analysis,
            "feishu_analysis": feishu_analysis,
            "drama_analysis": drama_analysis,
            "feishu_filter": filter_stats,
            "group_revenue": None,
            "optimizer_weights": None,
            "group_quotas": [],
            "optimizer_quotas": [],
            "proposals": [],
            "skipped": [],
            "summary": "无法分配：BI 中未找到可用优化师，请检查分组或映射配置。",
        }

    workload = {w["optimizer"]: w["assigned_count"] for w in feishu_analysis["workload"]}
    for opt in bi_optimizers:
        workload.setdefault(opt, 0)

    proposals: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    group_quotas: list[dict[str, Any]] = []
    optimizer_quotas: list[dict[str, Any]] = []
    group_revenue = None
    optimizer_weights = None
    opt_group_map: dict[str, str] = {}
    manual_overrides = manual_overrides or {}

    auto_rows = []
    for row in candidate_rows:
        if row["record_id"] in manual_overrides:
            chosen = _normalize(manual_overrides[row["record_id"]])
            if chosen:
                proposals.append({
                    "record_id": row["record_id"],
                    "drama": row.get("drama", ""),
                    "group": "",
                    "fields_snapshot": row["fields"],
                    "suggested_optimizer": chosen,
                    "reason": "用户手动指定",
                    "editable": True,
                })
                workload[chosen] = workload.get(chosen, 0) + 1
        else:
            auto_rows.append(row)
    auto_rows.sort(key=lambda r: r.get("record_id", ""))

    if strategy == "optimizer_weight":
        optimizer_weights = analyze_optimizer_weights(
            bi_df,
            eligible_optimizers=bi_optimizers,
            excluded_optimizers=excluded_optimizers,
            cost_field=cost_field,
            roas_field=roas_field,
        )
        if auto_rows:
            auto_proposals, optimizer_quotas = assign_dramas_by_optimizer_weight(
                auto_rows,
                optimizer_weights,
                workload=workload,
            )
            proposals.extend(auto_proposals)
    else:
        opt_group_map = resolve_optimizer_groups(
            bi_optimizers,
            optimizer_to_group=optimizer_to_group,
            groups_config=groups_config,
        )
        group_revenue = analyze_group_revenue(
            bi_df,
            optimizer_to_group=opt_group_map,
            groups_config=groups_config,
            excluded_optimizers=excluded_optimizers,
            revenue_mode=revenue_mode,
            cost_field=cost_field,
            roas_field=roas_field,
            revenue_field=revenue_field,
        )
        current_group_assigned = _count_group_assigned(feishu_analysis["filled"], opt_group_map)
        if auto_rows:
            auto_proposals, group_quotas = assign_dramas_by_revenue_share(
                auto_rows,
                group_revenue,
                opt_group_map,
                workload,
                current_group_assigned=current_group_assigned,
            )
            proposals.extend(auto_proposals)
        if not group_quotas and candidate_rows:
            group_quotas = build_group_quotas(
                group_revenue,
                len(candidate_rows),
                current_group_assigned=current_group_assigned,
            )

    proposals = apply_mappings_to_proposals(proposals, mappings)

    assigned_ids = {p["record_id"] for p in proposals}
    for row in feishu_analysis["filled"]:
        skipped.append({
            "record_id": row["record_id"],
            "drama": row.get("drama", ""),
            "optimizer": row.get("optimizer", ""),
            "group": opt_group_map.get(row.get("optimizer", ""), ""),
            "reason": "已分配，禁止修改",
        })
    for row in candidate_rows:
        if row["record_id"] not in assigned_ids:
            skipped.append({
                "record_id": row["record_id"],
                "drama": row.get("drama", ""),
                "reason": "筛选范围内待分配但未生成建议",
            })

    strategy_label = "优化师权重" if strategy == "optimizer_weight" else "组收入占比"
    summary = (
        f"{filter_stats.get('summary', '')} "
        f"策略={strategy_label}，建议分配 {len([p for p in proposals if p.get('reason') != '用户手动指定'])} 条。"
    )

    return {
        "bi_analysis": bi_analysis,
        "feishu_analysis": feishu_analysis,
        "drama_analysis": drama_analysis,
        "feishu_filter": filter_stats,
        "group_revenue": group_revenue,
        "optimizer_weights": optimizer_weights,
        "group_quotas": group_quotas,
        "optimizer_quotas": optimizer_quotas,
        "proposals": proposals,
        "skipped": skipped,
        "strategy": strategy,
        "revenue_mode": revenue_mode,
        "optimizer_field": optimizer_field,
        "drama_field": drama_field,
        "language_field": language_field,
        "assignment_date_field": assignment_date_field,
        "available_optimizers": bi_optimizers,
        "optimizer_to_group": opt_group_map,
        "optimizer_mappings": mappings,
        "summary": summary.strip(),
        "candidate_record_ids": sorted(r.get("record_id", "") for r in candidate_rows),
    }
