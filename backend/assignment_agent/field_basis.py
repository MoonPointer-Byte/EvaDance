"""基于 BI / 分配分析结果推导字段填写依据与可写性。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from backend.integrations.feishu_scraper.scraper import flatten_field_value

from .field_rules import detect_assignment_date_field, get_type_info
from .optimizer_mapping import format_group_optimizers_for_feishu, format_optimizer_for_feishu

READONLY_FEISHU_TYPES = {17, 18, 19, 20, 21}

BASIS_LABELS = {
    "assignment.optimizer": "分配优化师",
    "assignment.group": "分配所属组",
    "assignment.date": "分配日期",
    "bi.metric": "BI 指标",
    "none": "无填写依据",
}

GROUP_FIELD_CANDIDATES = ["组", "分组", "所属组", "优化师组"]

# 可从「优化师绩效汇总」回填的 BI 列（analyze_bi_data 输出的字段）
BI_FILLABLE_METRICS: dict[str, str] = {
    "消耗": "total_cost",
    "首日收入": "total_revenue",
    "收入": "total_revenue",
    "ROI0": "avg_roi",
    "roi0": "avg_roi",
    "GP1": "avg_gp1",
    "gp1": "avg_gp1",
}

# BI 中与飞书同名列、但不能按优化师汇总回填的维度列
BI_NON_FILLABLE_COLUMNS = {"日期", "优化师"}


@dataclass
class AnalysisContext:
    bi_columns: list[str] = field(default_factory=list)
    bi_analysis: dict[str, Any] = field(default_factory=dict)
    group_revenue: dict[str, Any] | None = None
    optimizer_field: str = "优化师"
    assignment_date_field: str | None = None
    drama_field: str | None = None
    strategy: str = "revenue_share"
    bi_period: dict[str, str] = field(default_factory=dict)
    assignment_date: str = ""
    optimizer_to_group: dict[str, str] = field(default_factory=dict)
    optimizer_mappings: dict[str, dict[str, str]] = field(default_factory=dict)
    mention_optimizer: bool = True


def _normalize_key(value: Any) -> str:
    return str(value or "").strip().lower()


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, list):
        return len(value) == 0 or all(_is_empty(v) for v in value)
    return str(flatten_field_value(value) or "").strip() == ""


def _detect_group_field(field_names: list[str]) -> str | None:
    for candidate in GROUP_FIELD_CANDIDATES:
        if candidate in field_names:
            return candidate
    norm_map = {_normalize_key(n): n for n in field_names}
    for candidate in GROUP_FIELD_CANDIDATES:
        if candidate.lower() in norm_map:
            return norm_map[candidate.lower()]
    return None


def match_bi_column(field_name: str, bi_columns: list[str]) -> str | None:
    """将飞书字段名与 BI 列名匹配。"""
    norm_bi = {_normalize_key(c): c for c in bi_columns}
    norm_name = _normalize_key(field_name)
    if norm_name in norm_bi:
        return norm_bi[norm_name]
    if field_name in bi_columns:
        return field_name
    for col in bi_columns:
        ncol = _normalize_key(col)
        if ncol and (ncol in norm_name or norm_name in ncol):
            return col
    return None


def match_bi_metric_column(field_name: str, bi_columns: list[str]) -> str | None:
    """仅匹配可从优化师绩效汇总回填的 BI 指标列。"""
    col = match_bi_column(field_name, bi_columns)
    if not col:
        return None
    if col in BI_NON_FILLABLE_COLUMNS:
        return None
    norm_col = _normalize_key(col)
    for metric_name in BI_FILLABLE_METRICS:
        if _normalize_key(metric_name) == norm_col:
            return col
    return None


def get_bi_metric_key(bi_column: str) -> str | None:
    if bi_column in BI_FILLABLE_METRICS:
        return BI_FILLABLE_METRICS[bi_column]
    norm = _normalize_key(bi_column)
    for name, key in BI_FILLABLE_METRICS.items():
        if _normalize_key(name) == norm:
            return key
    return None


def _optimizer_stats(bi_analysis: dict[str, Any], optimizer: str) -> dict[str, Any] | None:
    for item in bi_analysis.get("optimizers", []):
        if item.get("optimizer") == optimizer:
            return item
    return None


def _group_share_detail(group_revenue: dict[str, Any] | None, group_name: str) -> dict[str, Any]:
    if not group_revenue:
        return {}
    for g in group_revenue.get("groups", []):
        if g.get("group") == group_name:
            return {
                "group": group_name,
                "revenue": g.get("revenue"),
                "share_percent": g.get("share_percent"),
                "members": g.get("members", []),
                "member_revenues": g.get("member_revenues", []),
            }
    return {}


def discover_field_bases(
    fields_meta: list[dict[str, Any]],
    ctx: AnalysisContext,
    *,
    enabled_fields: list[str] | None = None,
    field_bindings: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """
    获取全部飞书原始字段后，根据 BI / 分配分析结果判断哪些字段有填写依据。
    仅有依据的字段才可被用户启用写入。
    """
    field_names = [f.get("field_name", "") for f in fields_meta if f.get("field_name")]
    group_field = _detect_group_field(field_names)
    bindings = field_bindings or {}
    enabled_set = set(enabled_fields or [])
    has_enabled_pref = enabled_fields is not None and len(enabled_fields) > 0

    bases: list[dict[str, Any]] = []
    for meta in fields_meta:
        name = meta.get("field_name", "")
        if not name:
            continue
        ftype = int(meta.get("type", 1))
        type_info = get_type_info(ftype)
        basis_type = bindings.get(name, "none")
        bi_column: str | None = None
        basis_summary = ""
        basis_source = ""
        basis_query: dict[str, Any] = {}

        if basis_type == "none":
            if name == ctx.optimizer_field:
                basis_type = "assignment.optimizer"
            elif ctx.assignment_date_field and name == ctx.assignment_date_field:
                basis_type = "assignment.date"
            elif group_field and name == group_field and ctx.group_revenue:
                basis_type = "assignment.group"
            elif name == ctx.drama_field:
                basis_type = "none"
            else:
                bi_column = match_bi_metric_column(name, ctx.bi_columns)
                if bi_column and ctx.bi_analysis.get("optimizers"):
                    basis_type = "bi.metric"
                else:
                    matched = match_bi_column(name, ctx.bi_columns)
                    if matched in BI_NON_FILLABLE_COLUMNS:
                        basis_type = "none"
                        if matched == "日期":
                            basis_summary = (
                                "「日期」是 BI 的统计维度（按日明细），"
                                "分配结果无法生成单一日期值。如需记录分配时间请使用「分配日期」字段。"
                            )
                        else:
                            basis_summary = f"BI 列「{matched}」为维度字段，不能按优化师汇总回填。"

        if basis_type == "assignment.optimizer":
            strategy_label = "优化师权重" if ctx.strategy == "optimizer_weight" else "组收入占比"
            basis_source = f"BI 分析 + {strategy_label}分配"
            if ctx.strategy == "optimizer_weight":
                mention_hint = (
                    "写入时将按 open_id @ 对应人员。"
                    if ctx.mention_optimizer
                    else "写入时使用姓名文本（不 @）。"
                )
                basis_summary = (
                    "待分配记录将写入分配算法选出的优化师；"
                    f"依据为上一周期各优化师收入权重与当前负载。{mention_hint}"
                )
            else:
                mention_hint = (
                    "按组分配时优化师栏将 @ 该组全部成员；"
                    if ctx.mention_optimizer
                    else "按组分配时优化师栏写入组内成员姓名（不 @）；"
                )
                basis_summary = (
                    "待分配记录将写入分配算法选出的优化师；"
                    f"{mention_hint}组内负载最低者为主负责人。"
                )
            basis_query = {
                "strategy": ctx.strategy,
                "optimizer_field": ctx.optimizer_field,
                "bi_period": ctx.bi_period,
                "revenue_field": (ctx.group_revenue or {}).get("revenue_field"),
                "group_revenue": (ctx.group_revenue or {}).get("groups", []),
                "bi_optimizer_count": ctx.bi_analysis.get("optimizer_count", 0),
            }
        elif basis_type == "assignment.group":
            basis_source = "分配算法"
            basis_summary = "写入分配算法为记录指定的所属组。"
            basis_query = {
                "strategy": ctx.strategy,
                "group_field": name,
                "group_revenue": (ctx.group_revenue or {}).get("groups", []),
            }
        elif basis_type == "assignment.date":
            basis_source = "分配操作"
            basis_summary = f"写入本次分配日期（{ctx.assignment_date or '今天'}）。"
            basis_query = {
                "assignment_date": ctx.assignment_date or date.today().isoformat(),
                "assignment_date_field": name,
            }
        elif basis_type == "bi.metric":
            bi_column = bi_column or match_bi_metric_column(name, ctx.bi_columns)
            basis_source = "Satori BI 分析"
            metric_key = get_bi_metric_key(bi_column or "")
            basis_summary = (
                f"根据分配结果中的优化师，回填其在 BI 上一周期的「{bi_column}」"
                f"（汇总指标：{metric_key or '未知'}）。"
            )
            basis_query = {
                "bi_column": bi_column,
                "bi_period": ctx.bi_period,
                "bi_analysis_summary": ctx.bi_analysis.get("summary"),
                "sample_optimizers": [
                    {
                        "optimizer": o.get("optimizer"),
                        "total_cost": o.get("total_cost"),
                        "total_revenue": o.get("total_revenue"),
                        "avg_roi": o.get("avg_roi"),
                        "avg_gp1": o.get("avg_gp1"),
                    }
                    for o in ctx.bi_analysis.get("optimizers", [])[:5]
                ],
            }
        else:
            basis_type = "none"
            if ftype in READONLY_FEISHU_TYPES:
                basis_summary = f"系统字段（{type_info['label']}），不参与自动填写。"
            elif name == ctx.drama_field:
                basis_summary = "剧目为分配输入信息，当前分析不产生可回填依据。"
            else:
                basis_summary = "当前 BI / 分配分析未产生该字段的填写依据。"

        has_basis = basis_type != "none"
        modifiable = has_basis and ftype not in READONLY_FEISHU_TYPES
        if has_enabled_pref:
            enabled = modifiable and name in enabled_set
        else:
            enabled = modifiable and basis_type in {
                "assignment.optimizer",
                "assignment.date",
            }

        bases.append({
            "field_name": name,
            "field_type": ftype,
            "type_label": type_info["label"],
            "has_basis": has_basis,
            "modifiable": modifiable,
            "enabled": enabled,
            "basis_type": basis_type,
            "basis_label": BASIS_LABELS.get(basis_type, basis_type),
            "basis_source": basis_source,
            "basis_summary": basis_summary,
            "basis_query": basis_query,
            "bi_column": bi_column,
            "lock_record": basis_type == "assignment.optimizer",
        })
    return bases


def resolve_field_fill(
    field_base: dict[str, Any],
    proposal: dict[str, Any],
    ctx: AnalysisContext,
) -> tuple[Any, dict[str, Any] | None]:
    """为单条记录解析字段值及可查询依据。"""
    basis_type = field_base.get("basis_type", "none")
    if basis_type == "none" or not field_base.get("enabled"):
        return None, None

    optimizer = proposal.get("optimizer") or proposal.get("suggested_optimizer") or ""
    group = proposal.get("group") or ctx.optimizer_to_group.get(optimizer, optimizer)
    drama = proposal.get("drama", "")

    if basis_type == "assignment.optimizer":
        group_members = proposal.get("group_members") or []
        if ctx.strategy == "revenue_share" and group_members:
            value = group_members
            write_target = "、".join(str(m) for m in group_members)
        else:
            value = optimizer
            write_target = optimizer
        group_detail = _group_share_detail(ctx.group_revenue, group)
        detail = {
            "basis_type": basis_type,
            "basis_label": field_base.get("basis_label"),
            "summary": proposal.get("reason") or field_base.get("basis_summary"),
            "query": {
                "record_id": proposal.get("record_id"),
                "drama": drama,
                "optimizer": optimizer,
                "group": group,
                "group_members": group_members,
                "write_target": write_target,
                "allocation_reason": proposal.get("reason"),
                "group_revenue_share": group_detail,
                "bi_period": ctx.bi_period,
                "strategy": ctx.strategy,
            },
        }
        return value, detail

    if basis_type == "assignment.group":
        value = group
        detail = {
            "basis_type": basis_type,
            "basis_label": field_base.get("basis_label"),
            "summary": f"分配至组「{group}」",
            "query": {
                "record_id": proposal.get("record_id"),
                "group": group,
                "group_revenue_share": _group_share_detail(ctx.group_revenue, group),
                "allocation_reason": proposal.get("reason"),
            },
        }
        return value, detail

    if basis_type == "assignment.date":
        value = ctx.assignment_date or date.today().isoformat()
        detail = {
            "basis_type": basis_type,
            "basis_label": field_base.get("basis_label"),
            "summary": f"分配操作日期 {value}",
            "query": {
                "record_id": proposal.get("record_id"),
                "assignment_date": value,
                "field_name": field_base.get("field_name"),
            },
        }
        return value, detail

    if basis_type == "bi.metric":
        bi_column = field_base.get("bi_column") or field_base.get("basis_query", {}).get("bi_column")
        stats = _optimizer_stats(ctx.bi_analysis, optimizer) if optimizer else None
        if not stats or not bi_column:
            return None, None
        key = get_bi_metric_key(bi_column)
        value = stats.get(key) if key else None
        if value is None:
            return None, {
                "basis_type": basis_type,
                "summary": f"BI 列「{bi_column}」无对应优化师汇总指标",
                "query": {"bi_column": bi_column, "optimizer": optimizer},
            }
        detail = {
            "basis_type": basis_type,
            "basis_label": field_base.get("basis_label"),
            "summary": f"优化师 {optimizer} 在 BI 上一周期的 {bi_column} = {value}",
            "query": {
                "record_id": proposal.get("record_id"),
                "optimizer": optimizer,
                "bi_column": bi_column,
                "metric_value": value,
                "optimizer_stats": stats,
                "bi_period": ctx.bi_period,
                "bi_analysis_summary": ctx.bi_analysis.get("summary"),
            },
        }
        return value, detail

    return None, None


def _to_feishu_value(raw_value: Any, field_type: int) -> Any:
    if raw_value is None:
        return None
    if field_type == 2:
        try:
            return float(raw_value)
        except (TypeError, ValueError):
            return None
    if field_type == 5:
        d = date.fromisoformat(str(raw_value)[:10])
        dt = datetime(d.year, d.month, d.day)
        return int(dt.timestamp() * 1000)
    if field_type == 7:
        return bool(raw_value)
    return str(raw_value)


def build_record_writes(
    proposal: dict[str, Any],
    record_fields: dict[str, Any],
    field_bases: list[dict[str, Any]],
    field_types: dict[str, int],
    ctx: AnalysisContext,
    *,
    empty_only: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
    """构建单条记录的写入内容与依据明细。"""
    fields: dict[str, Any] = {}
    details: list[dict[str, Any]] = []
    skip_record = False

    for base in field_bases:
        if base.get("lock_record"):
            current = record_fields.get(base["field_name"])
            if not _is_empty(current):
                skip_record = True
                details.append({
                    "field": base["field_name"],
                    "action": "skip_record",
                    "reason": f"优化师字段已有值，整条记录不修改",
                    "basis": None,
                })
                break

    if skip_record:
        return {}, details, True

    for base in field_bases:
        name = base["field_name"]
        if not base.get("has_basis") or not base.get("enabled"):
            details.append({
                "field": name,
                "action": "readonly",
                "reason": "无填写依据或未启用",
                "basis": {
                    "basis_summary": base.get("basis_summary"),
                    "has_basis": base.get("has_basis"),
                },
            })
            continue

        current = record_fields.get(name)
        if empty_only and not _is_empty(current):
            details.append({
                "field": name,
                "action": "skipped",
                "reason": "字段已有值",
                "basis": {"basis_summary": base.get("basis_summary")},
            })
            continue

        raw, basis_detail = resolve_field_fill(base, proposal, ctx)
        if _is_empty(raw):
            skip_reason = "分析结果中无可用值"
            if base.get("basis_type") == "bi.metric":
                bi_col = base.get("bi_column") or base.get("basis_query", {}).get("bi_column")
                if bi_col in BI_NON_FILLABLE_COLUMNS:
                    skip_reason = f"BI 列「{bi_col}」为统计维度，无法回填"
                elif basis_detail and basis_detail.get("summary"):
                    skip_reason = basis_detail["summary"]
            details.append({
                "field": name,
                "action": "skipped",
                "reason": skip_reason,
                "basis": basis_detail,
            })
            continue

        ftype = field_types.get(name, base.get("field_type", 1))
        group_members = proposal.get("group_members") or []
        if base.get("basis_type") == "assignment.optimizer":
            if ctx.strategy == "revenue_share" and group_members:
                if ctx.optimizer_mappings:
                    converted = format_group_optimizers_for_feishu(
                        group_members,
                        ctx.optimizer_mappings,
                        ftype,
                        mention=ctx.mention_optimizer,
                    )
                else:
                    converted = _to_feishu_value("、".join(str(m) for m in group_members), ftype)
            elif ctx.optimizer_mappings:
                bi_code = proposal.get("optimizer") or proposal.get("suggested_optimizer") or str(raw)
                converted = format_optimizer_for_feishu(
                    bi_code,
                    ctx.optimizer_mappings,
                    ftype,
                    mention=ctx.mention_optimizer,
                )
            else:
                converted = _to_feishu_value(raw if not isinstance(raw, list) else "、".join(str(m) for m in raw), ftype)
        else:
            converted = _to_feishu_value(raw, ftype)
        if converted is None:
            details.append({
                "field": name,
                "action": "skipped",
                "reason": "值格式与字段类型不匹配",
                "basis": basis_detail,
            })
            continue

        fields[name] = converted
        display_value = (
            "、".join(str(m) for m in raw)
            if isinstance(raw, list)
            else str(raw)
        )
        details.append({
            "field": name,
            "action": "write",
            "value": display_value,
            "reason": basis_detail.get("summary") if basis_detail else "",
            "basis": basis_detail,
        })

    return fields, details, False


def preview_record_writes(
    assignments: list[dict[str, Any]],
    records: list[dict[str, Any]],
    field_bases: list[dict[str, Any]],
    field_types: dict[str, int],
    ctx: AnalysisContext,
    *,
    empty_only: bool = True,
) -> list[dict[str, Any]]:
    record_map = {r["record_id"]: r for r in records}
    previews = []
    for item in assignments:
        record_id = item.get("record_id", "")
        record = record_map.get(record_id, {})
        proposal = {
            "record_id": record_id,
            "optimizer": item.get("optimizer") or item.get("suggested_optimizer"),
            "suggested_optimizer": item.get("optimizer") or item.get("suggested_optimizer"),
            "group": item.get("group"),
            "group_members": item.get("group_members") or [],
            "drama": item.get("drama"),
            "reason": item.get("reason"),
        }
        payload, details, skip = build_record_writes(
            proposal,
            record.get("fields", {}),
            field_bases,
            field_types,
            ctx,
            empty_only=empty_only,
        )
        previews.append({
            "record_id": record_id,
            "skip": skip,
            "fields_to_write": payload,
            "field_details": details,
            "proposal": proposal,
        })
    return previews


def build_analysis_context(
    analysis_result: dict[str, Any],
    *,
    bi_columns: list[str],
    bi_period: dict[str, str] | None = None,
    assignment_date: str | None = None,
    assignment_cfg: dict[str, Any] | None = None,
) -> AnalysisContext:
    assignment_cfg = assignment_cfg or {}
    prefs = assignment_cfg.get("write_preferences") or {}
    # 以当前写入偏好为准，避免前端缓存的 analysis_context 覆盖开关
    if "mention_optimizer" in prefs:
        mention = prefs.get("mention_optimizer", True)
    else:
        mention = analysis_result.get("mention_optimizer", True)
    return AnalysisContext(
        bi_columns=bi_columns,
        bi_analysis=analysis_result.get("bi_analysis", {}),
        group_revenue=analysis_result.get("group_revenue"),
        optimizer_field=analysis_result.get("optimizer_field")
        or assignment_cfg.get("optimizer_field", "优化师"),
        assignment_date_field=assignment_cfg.get("assignment_date_field"),
        drama_field=analysis_result.get("drama_field") or assignment_cfg.get("drama_field"),
        strategy=analysis_result.get("strategy") or assignment_cfg.get("strategy", "revenue_share"),
        bi_period=bi_period or {},
        assignment_date=assignment_date or date.today().isoformat(),
        optimizer_to_group=analysis_result.get("optimizer_to_group", {}),
        optimizer_mappings=analysis_result.get("optimizer_mappings", {}),
        mention_optimizer=bool(mention),
    )
