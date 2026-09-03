"""飞书剧目记录筛选：分配日期、语种、待分配优化师。"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from backend.integrations.feishu_scraper.scraper import flatten_field_value

LANGUAGE_FIELD_CANDIDATES = ["语种", "语言", "language", "Language", "语区"]

# 飞书表中用于筛选「本批分配日期」的字段（优先精确名，再回退「日期」）
DATE_FILTER_FIELD_CANDIDATES = [
    "分配日期",
    "指派日期",
    "分配时间",
    "安排日期",
    "上架日期",
    "播出日期",
    "日期",
]


def _normalize(value: Any) -> str:
    return str(flatten_field_value(value) if value is not None else "").strip()


def _is_empty(value: Any) -> bool:
    return _normalize(value) == ""


def detect_language_field(
    field_names: list[str],
    configured: str | None = None,
) -> str | None:
    if configured and configured in field_names:
        return configured
    for candidate in LANGUAGE_FIELD_CANDIDATES:
        if candidate in field_names:
            return candidate
    norm_map = {name.lower(): name for name in field_names}
    for candidate in LANGUAGE_FIELD_CANDIDATES:
        if candidate.lower() in norm_map:
            return norm_map[candidate.lower()]
    return None


def detect_date_filter_field(
    field_names: list[str],
    configured: str | None = None,
) -> str | None:
    """识别飞书表中用于分配日期筛选的字段。"""
    if configured and configured in field_names:
        return configured
    for candidate in DATE_FILTER_FIELD_CANDIDATES:
        if candidate in field_names:
            return candidate
    norm_map = {name.lower(): name for name in field_names}
    for candidate in DATE_FILTER_FIELD_CANDIDATES:
        if candidate.lower() in norm_map:
            return norm_map[candidate.lower()]
    return None


def _normalize_date_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(int(value) / 1000).date().isoformat()
        except (OSError, ValueError, OverflowError):
            return ""
    text = _normalize(value)
    if not text:
        return ""
    if len(text) >= 10 and text[4] == "-":
        return text[:10]
    slash_match = re.match(r"^(\d{4})[/.\-](\d{1,2})[/.\-](\d{1,2})", text)
    if slash_match:
        y, m, d = (int(slash_match.group(i)) for i in range(1, 4))
        try:
            return date(y, m, d).isoformat()
        except ValueError:
            return ""
    cn_match = re.match(r"^(\d{4})年(\d{1,2})月(\d{1,2})日?", text)
    if cn_match:
        y, m, d = (int(cn_match.group(i)) for i in range(1, 4))
        try:
            return date(y, m, d).isoformat()
        except ValueError:
            return ""
    return text


def _field_matches(value: Any, expected: str) -> bool:
    if not expected:
        return True
    if _is_empty(value):
        return False
    norm_expected = _normalize(expected)
    expected_date = _normalize_date_value(expected)
    norm_value = _normalize(value)
    date_value = _normalize_date_value(value)
    if expected_date and date_value:
        return date_value == expected_date
    if date_value and norm_expected[:10].replace("/", "-") == date_value:
        return True
    return norm_value == norm_expected or norm_expected in norm_value or norm_value in norm_expected


def list_field_values(
    records: list[dict[str, Any]],
    field_name: str | None,
    *,
    limit: int = 50,
) -> list[str]:
    if not field_name:
        return []
    seen: set[str] = set()
    values: list[str] = []
    for record in records:
        raw = record.get("fields", {}).get(field_name)
        val = _normalize(raw)
        if not val:
            continue
        date_val = _normalize_date_value(raw)
        display = date_val or val
        if display not in seen:
            seen.add(display)
            values.append(display)
        if len(values) >= limit:
            break
    return sorted(values)


def filter_records_for_assignment(
    records: list[dict[str, Any]],
    *,
    optimizer_field: str = "优化师",
    assignment_date_field: str | None = None,
    assignment_date: str | None = None,
    language_field: str | None = None,
    language: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    筛选待分配剧目：
    - 优化师栏为空
    - 可选：分配日期、语种
    """
    matched: list[dict[str, Any]] = []
    skipped_assigned = 0
    skipped_date = 0
    skipped_language = 0

    for record in records:
        fields = record.get("fields", {})
        optimizer_val = fields.get(optimizer_field)
        if not _is_empty(optimizer_val):
            skipped_assigned += 1
            continue

        if assignment_date_field and assignment_date:
            if not _field_matches(fields.get(assignment_date_field), assignment_date):
                skipped_date += 1
                continue

        if language_field and language:
            if not _field_matches(fields.get(language_field), language):
                skipped_language += 1
                continue

        matched.append(record)

    summary = (
        f"共 {len(records)} 条记录，待分配 {len(matched)} 条"
        f"（已分配 {skipped_assigned}，日期不符 {skipped_date}，语种不符 {skipped_language}）。"
    )
    if assignment_date_field and assignment_date:
        summary += f" 分配日期={assignment_date}。"
    if language_field and language:
        summary += f" 语种={language}。"

    return matched, {
        "total": len(records),
        "matched": len(matched),
        "skipped_assigned": skipped_assigned,
        "skipped_date": skipped_date,
        "skipped_language": skipped_language,
        "assignment_date_field": assignment_date_field,
        "assignment_date": assignment_date,
        "language_field": language_field,
        "language": language,
        "summary": summary,
    }
