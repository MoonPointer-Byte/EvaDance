"""飞书字段写入规则：识别字段类型、建议填入内容、控制可写/不可写。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from backend.integrations.feishu_scraper.scraper import flatten_field_value
from backend.integrations.feishu_scraper.writeback import build_field_type_map

# 飞书多维表格字段类型
FEISHU_FIELD_TYPES: dict[int, dict[str, str]] = {
    1: {"label": "文本", "format": "text", "example": "字符串"},
    2: {"label": "数字", "format": "number", "example": "数值"},
    3: {"label": "单选", "format": "single_select", "example": "选项之一"},
    4: {"label": "多选", "format": "multi_select", "example": "多个选项"},
    5: {"label": "日期", "format": "date", "example": "YYYY-MM-DD"},
    7: {"label": "复选框", "format": "checkbox", "example": "true/false"},
    11: {"label": "人员", "format": "user", "example": "飞书用户"},
    13: {"label": "电话", "format": "phone", "example": "电话号码"},
    15: {"label": "超链接", "format": "url", "example": "URL"},
    17: {"label": "附件", "format": "attachment", "example": "文件"},
    18: {"label": "单向关联", "format": "link", "example": "关联记录"},
    19: {"label": "查找引用", "format": "lookup", "example": "引用值"},
    20: {"label": "公式", "format": "formula", "example": "自动计算"},
    21: {"label": "双向关联", "format": "duplex_link", "example": "关联记录"},
    22: {"label": "地理位置", "format": "location", "example": "地点"},
    23: {"label": "群组", "format": "group", "example": "飞书群组"},
}

WRITE_MODES = {
    "never": "禁止写入",
    "empty_only": "仅空白时写入",
    "always": "始终覆盖",
}

VALUE_SOURCES = {
    "none": "不填入（只读）",
    "optimizer": "分配优化师",
    "assignment_date": "分配日期",
    "group": "所属组",
    "drama": "剧目名称",
    "static": "固定值",
}

# 按字段名自动推断
NAME_HINTS: list[tuple[list[str], dict[str, Any]]] = [
    (["优化师", "投手", "负责人", "optimizer"], {
        "writable": True,
        "write_mode": "empty_only",
        "value_source": "optimizer",
        "lock_record": True,
    }),
    (["分配日期", "指派日期", "分配时间", "安排日期"], {
        "writable": True,
        "write_mode": "empty_only",
        "value_source": "assignment_date",
        "lock_record": False,
    }),
    (["剧目", "剧名", "短剧", "产品", "产品名称", "名称"], {
        "writable": False,
        "write_mode": "never",
        "value_source": "none",
        "lock_record": False,
    }),
    (["消耗", "首日收入", "收入", "ROI", "GP", "roi"], {
        "writable": False,
        "write_mode": "never",
        "value_source": "none",
        "lock_record": False,
    }),
    (["日期", "上架", "排期", "周期"], {
        "writable": False,
        "write_mode": "never",
        "value_source": "none",
        "lock_record": False,
    }),
]

READONLY_TYPES = {17, 18, 19, 20, 21}  # 附件、关联、公式等通常不自动写

ASSIGNMENT_DATE_CANDIDATES = [
    "分配日期",
    "指派日期",
    "分配时间",
    "安排日期",
]


@dataclass
class FieldWriteRule:
    field_name: str
    field_type: int = 1
    type_label: str = "文本"
    content_format: str = "text"
    writable: bool = False
    write_mode: str = "never"
    value_source: str = "none"
    static_value: str = ""
    lock_record: bool = False
    expected_content: str = ""
    auto_suggested: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "field_name": self.field_name,
            "field_type": self.field_type,
            "type_label": self.type_label,
            "content_format": self.content_format,
            "writable": self.writable,
            "write_mode": self.write_mode,
            "value_source": self.value_source,
            "static_value": self.static_value,
            "lock_record": self.lock_record,
            "expected_content": self.expected_content,
            "auto_suggested": self.auto_suggested,
        }


def _normalize(value: Any) -> str:
    return str(value or "").strip()


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    return _normalize(flatten_field_value(value)) == ""


def get_type_info(field_type: int) -> dict[str, str]:
    return FEISHU_FIELD_TYPES.get(field_type, {
        "label": f"类型{field_type}",
        "format": "unknown",
        "example": "未知",
    })


def _match_name_hint(field_name: str) -> dict[str, Any] | None:
    norm = field_name.lower()
    for keywords, rule in NAME_HINTS:
        for kw in keywords:
            if kw.lower() in norm or norm in kw.lower():
                return rule
    return None


def _build_expected_content(field_name: str, field_type: int, value_source: str) -> str:
    type_info = get_type_info(field_type)
    source_label = VALUE_SOURCES.get(value_source, value_source)

    if value_source == "optimizer":
        return f"优化师姓名（{type_info['label']}）"
    if value_source == "assignment_date":
        return f"分配日期（{type_info['label']}，如 {type_info['example']}）"
    if value_source == "group":
        return f"优化师所属组名（{type_info['label']}）"
    if value_source == "drama":
        return f"剧目名称（{type_info['label']}）"
    if value_source == "static":
        return f"固定值（{type_info['label']}）"
    if value_source == "none":
        return f"只读，不自动填入（{type_info['label']}）"
    return f"{source_label}（{type_info['label']}）"


def suggest_field_rule(field_meta: dict[str, Any]) -> FieldWriteRule:
    """根据字段元数据自动建议写入规则。"""
    name = field_meta.get("field_name", "")
    ftype = int(field_meta.get("type", 1))
    type_info = get_type_info(ftype)
    hint = _match_name_hint(name)

    if ftype in READONLY_TYPES:
        rule = FieldWriteRule(
            field_name=name,
            field_type=ftype,
            type_label=type_info["label"],
            content_format=type_info["format"],
            writable=False,
            write_mode="never",
            value_source="none",
            expected_content=f"系统/关联字段，不建议自动写入（{type_info['label']}）",
        )
        return rule

    if hint:
        rule = FieldWriteRule(
            field_name=name,
            field_type=ftype,
            type_label=type_info["label"],
            content_format=type_info["format"],
            writable=hint["writable"],
            write_mode=hint["write_mode"],
            value_source=hint["value_source"],
            lock_record=hint.get("lock_record", False),
        )
        rule.expected_content = _build_expected_content(name, ftype, rule.value_source)
        return rule

    # 默认：文本可尝试静态/不写入，数字日期只读
    if ftype == 5:
        writable, source = False, "none"
    elif ftype == 2:
        writable, source = False, "none"
    else:
        writable, source = False, "none"

    rule = FieldWriteRule(
        field_name=name,
        field_type=ftype,
        type_label=type_info["label"],
        content_format=type_info["format"],
        writable=writable,
        write_mode="never" if not writable else "empty_only",
        value_source=source,
    )
    rule.expected_content = _build_expected_content(name, ftype, source)
    return rule


def merge_saved_rule(suggested: FieldWriteRule, saved: dict[str, Any] | None) -> FieldWriteRule:
    """用户保存的规则覆盖自动建议。"""
    if not saved:
        return suggested
    data = suggested.to_dict()
    for key in ("writable", "write_mode", "value_source", "static_value", "lock_record"):
        if key in saved and saved[key] is not None:
            data[key] = saved[key]
    data["auto_suggested"] = False
    data["expected_content"] = _build_expected_content(
        data["field_name"], data["field_type"], data["value_source"]
    )
    return FieldWriteRule(**{k: data[k] for k in FieldWriteRule.__dataclass_fields__})


def build_field_rules(
    fields_meta: list[dict[str, Any]],
    saved_rules: dict[str, dict[str, Any]] | None = None,
) -> list[FieldWriteRule]:
    saved_rules = saved_rules or {}
    rules = []
    for meta in fields_meta:
        name = meta.get("field_name", "")
        if not name:
            continue
        suggested = suggest_field_rule(meta)
        rules.append(merge_saved_rule(suggested, saved_rules.get(name)))
    return rules


def rules_to_dict_list(rules: list[FieldWriteRule]) -> list[dict[str, Any]]:
    return [r.to_dict() for r in rules]


def rules_from_config(assignment_cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return assignment_cfg.get("field_rules", {}) or {}


def detect_assignment_date_field(
    field_names: list[str],
    configured: str | None = None,
) -> str | None:
    """自动识别飞书表格中的分配日期字段。"""
    if configured and configured in field_names:
        return configured
    for candidate in ASSIGNMENT_DATE_CANDIDATES:
        if candidate in field_names:
            return candidate
    norm_map = {name.lower(): name for name in field_names}
    for candidate in ASSIGNMENT_DATE_CANDIDATES:
        if candidate.lower() in norm_map:
            return norm_map[candidate.lower()]
    return None


def get_field_rules_options() -> dict[str, dict[str, str]]:
    return {
        "write_modes": WRITE_MODES,
        "value_sources": VALUE_SOURCES,
        "field_types": {str(k): v["label"] for k, v in FEISHU_FIELD_TYPES.items()},
    }


@dataclass
class WriteContext:
    assignment_date: date = field(default_factory=date.today)
    static_overrides: dict[str, str] = field(default_factory=dict)


def _parse_date(value: date | str | None) -> date:
    if value is None:
        return date.today()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _to_feishu_value(raw_value: Any, field_type: int) -> Any:
    if raw_value is None:
        return None
    if field_type == 2:
        try:
            return float(raw_value)
        except (TypeError, ValueError):
            return None
    if field_type == 5:
        d = _parse_date(str(raw_value)[:10]) if not isinstance(raw_value, date) else raw_value
        dt = datetime(d.year, d.month, d.day)
        return int(dt.timestamp() * 1000)
    if field_type == 7:
        return bool(raw_value)
    return str(raw_value)


def resolve_field_value(
    rule: FieldWriteRule,
    proposal: dict[str, Any],
    ctx: WriteContext,
) -> Any:
    source = rule.value_source
    if source == "none" or not rule.writable:
        return None
    if source == "optimizer":
        return proposal.get("optimizer") or proposal.get("suggested_optimizer")
    if source == "assignment_date":
        return ctx.assignment_date.isoformat()
    if source == "group":
        return proposal.get("group")
    if source == "drama":
        return proposal.get("drama")
    if source == "static":
        return ctx.static_overrides.get(rule.field_name) or rule.static_value
    return None


def should_write_field(
    rule: FieldWriteRule,
    current_value: Any,
) -> tuple[bool, str]:
    if not rule.writable or rule.write_mode == "never" or rule.value_source == "none":
        return False, "规则禁止写入"
    if rule.write_mode == "empty_only" and not _is_empty(current_value):
        return False, "字段已有值，跳过"
    if rule.write_mode == "always":
        return True, "允许覆盖写入"
    return True, "空白字段，允许写入"


def build_write_payload(
    proposal: dict[str, Any],
    record_fields: dict[str, Any],
    rules: list[FieldWriteRule],
    field_types: dict[str, int],
    ctx: WriteContext,
) -> tuple[dict[str, Any], list[dict[str, str]], bool]:
    """
    为单条记录构建写入字段。
    返回: (fields_to_write, field_details, skip_record)
    """
    fields: dict[str, Any] = {}
    details: list[dict[str, str]] = []
    skip_record = False

    for rule in rules:
        if rule.lock_record:
            current = record_fields.get(rule.field_name)
            if not _is_empty(current):
                skip_record = True
                details.append({
                    "field": rule.field_name,
                    "action": "skip_record",
                    "reason": f"锁定字段「{rule.field_name}」已有值",
                })
                break

    if skip_record:
        return {}, details, True

    for rule in rules:
        if not rule.writable or rule.value_source == "none":
            details.append({
                "field": rule.field_name,
                "action": "readonly",
                "reason": "只读字段",
                "expected": rule.expected_content,
            })
            continue

        current = record_fields.get(rule.field_name)
        ok, reason = should_write_field(rule, current)
        if not ok:
            details.append({
                "field": rule.field_name,
                "action": "skipped",
                "reason": reason,
                "expected": rule.expected_content,
            })
            continue

        raw = resolve_field_value(rule, proposal, ctx)
        if _is_empty(raw):
            details.append({
                "field": rule.field_name,
                "action": "skipped",
                "reason": "无可用填入值",
            })
            continue

        ftype = field_types.get(rule.field_name, rule.field_type)
        converted = _to_feishu_value(raw, ftype)
        if converted is None:
            details.append({
                "field": rule.field_name,
                "action": "skipped",
                "reason": "值格式不匹配",
            })
            continue

        fields[rule.field_name] = converted
        details.append({
            "field": rule.field_name,
            "action": "write",
            "value": str(raw),
            "reason": reason,
            "expected": rule.expected_content,
        })

    return fields, details, False


def preview_writes(
    assignments: list[dict[str, Any]],
    records: list[dict[str, Any]],
    rules: list[FieldWriteRule],
    field_types: dict[str, int],
    ctx: WriteContext,
) -> list[dict[str, Any]]:
    record_map = {r["record_id"]: r for r in records}
    previews = []
    for item in assignments:
        record_id = item.get("record_id", "")
        record = record_map.get(record_id, {})
        fields_data = record.get("fields", {})
        proposal = {
            "record_id": record_id,
            "optimizer": item.get("optimizer") or item.get("suggested_optimizer"),
            "suggested_optimizer": item.get("optimizer") or item.get("suggested_optimizer"),
            "group": item.get("group"),
            "drama": item.get("drama"),
        }
        payload, details, skip = build_write_payload(
            proposal, fields_data, rules, field_types, ctx
        )
        previews.append({
            "record_id": record_id,
            "skip": skip,
            "fields_to_write": payload,
            "field_details": details,
            "proposal": proposal,
        })
    return previews
