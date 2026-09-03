"""剧目信息识别与优化师-剧目关联分析。"""

from __future__ import annotations

from typing import Any

from backend.integrations.feishu_scraper.scraper import flatten_field_value

DRAMA_FIELD_CANDIDATES = [
    "剧目",
    "剧名",
    "短剧",
    "产品",
    "产品名称",
    "应用",
    "App",
    "appcode",
    "名称",
    "项目",
]

ASSIGNMENT_INFO_FIELDS = [
    "优化师",
    "日期",
    "排期",
    "状态",
    "备注",
]


def _normalize(value: Any) -> str:
    return str(flatten_field_value(value) if value is not None else "").strip()


def _is_empty(value: Any) -> bool:
    return _normalize(value) == ""


def detect_drama_field(
    field_names: list[str],
    configured: str | None = None,
) -> str | None:
    """自动识别飞书表格中的剧目字段。"""
    if configured and configured in field_names:
        return configured
    for candidate in DRAMA_FIELD_CANDIDATES:
        if candidate in field_names:
            return candidate
    norm_map = {name.lower(): name for name in field_names}
    for candidate in DRAMA_FIELD_CANDIDATES:
        if candidate.lower() in norm_map:
            return norm_map[candidate.lower()]
    return None


def extract_record_fields(fields: dict[str, Any]) -> dict[str, str]:
    """将飞书记录字段扁平化为字符串字典。"""
    return {k: _normalize(v) for k, v in fields.items()}


def get_drama_name(fields: dict[str, Any], drama_field: str | None) -> str:
    """读取剧目名称；主字段为空时尝试其他候选字段。"""
    if drama_field:
        value = _normalize(fields.get(drama_field))
        if value:
            return value
    for candidate in DRAMA_FIELD_CANDIDATES:
        if candidate == drama_field:
            continue
        value = _normalize(fields.get(candidate))
        if value:
            return value
    return ""


def drama_display_name(drama: str) -> str:
    return drama or "（未填写剧目）"


def analyze_drama_context(
    records: list[dict[str, Any]],
    *,
    drama_field: str | None,
    optimizer_field: str = "优化师",
) -> dict[str, Any]:
    """分析飞书表格中的剧目信息与分配关联。"""
    dramas: dict[str, dict[str, Any]] = {}
    unassigned_dramas: list[str] = []
    optimizer_dramas: dict[str, set[str]] = {}
    drama_optimizers: dict[str, set[str]] = {}
    records_detail: list[dict[str, Any]] = []

    for record in records:
        record_id = record.get("record_id", "")
        raw_fields = record.get("fields", {})
        flat = extract_record_fields(raw_fields)
        drama = get_drama_name(raw_fields, drama_field) if drama_field else ""
        optimizer = _normalize(raw_fields.get(optimizer_field))

        item = {
            "record_id": record_id,
            "drama": drama or "（未填写剧目）",
            "optimizer": optimizer,
            "fields": flat,
            "is_assigned": not _is_empty(optimizer),
        }
        records_detail.append(item)

        drama_key = drama or "（未填写剧目）"
        if drama_key not in dramas:
            dramas[drama_key] = {
                "drama": drama_key,
                "total": 0,
                "assigned": 0,
                "unassigned": 0,
                "optimizers": [],
            }
        dramas[drama_key]["total"] += 1
        if item["is_assigned"]:
            dramas[drama_key]["assigned"] += 1
            optimizer_dramas.setdefault(optimizer, set()).add(drama_key)
            drama_optimizers.setdefault(drama_key, set()).add(optimizer)
        else:
            dramas[drama_key]["unassigned"] += 1
            if drama and drama not in unassigned_dramas:
                unassigned_dramas.append(drama)

    for info in dramas.values():
        info["optimizers"] = sorted(drama_optimizers.get(info["drama"], set()))

    drama_list = sorted(dramas.values(), key=lambda x: (-x["unassigned"], -x["total"], x["drama"]))

    summary = (
        f"共识别 {len(drama_list)} 个剧目/条目，"
        f"待分配 {sum(d['unassigned'] for d in drama_list)} 条。"
    )
    if drama_field:
        summary = f"剧目字段「{drama_field}」：" + summary
    else:
        summary = "未配置剧目字段，将仅依据负载与 BI 绩效分配。" + summary

    return {
        "drama_field": drama_field,
        "dramas": drama_list,
        "unassigned_dramas": unassigned_dramas,
        "optimizer_dramas": {
            k: sorted(v) for k, v in sorted(optimizer_dramas.items())
        },
        "drama_optimizers": {
            k: sorted(v) for k, v in sorted(drama_optimizers.items())
        },
        "records": records_detail,
        "summary": summary,
    }
