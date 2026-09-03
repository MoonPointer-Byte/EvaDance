"""BI 优化师缩写 ↔ 飞书人员映射。"""

from __future__ import annotations

from typing import Any

from backend.integrations.feishu_scraper.settings import load_config

import yaml


def load_optimizer_mappings(config_path: str = "config.yaml") -> dict[str, dict[str, str]]:
    config = load_config(config_path)
    raw = config.get("assignment", {}).get("optimizer_mappings", {}) or {}
    result: dict[str, dict[str, str]] = {}
    for bi_code, info in raw.items():
        code = str(bi_code).strip()
        if not code:
            continue
        if isinstance(info, str):
            result[code] = {"display_name": info, "open_id": ""}
        else:
            result[code] = {
                "display_name": str(info.get("display_name") or info.get("name") or code).strip(),
                "open_id": str(info.get("open_id") or info.get("user_id") or "").strip(),
            }
    return result


def save_optimizer_mappings(
    config_path: str,
    mappings: dict[str, dict[str, str]],
) -> dict[str, Any]:
    with open(config_path, encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    assignment = config.setdefault("assignment", {})
    assignment["optimizer_mappings"] = {
        code: {
            "display_name": info.get("display_name", code),
            "open_id": info.get("open_id", ""),
        }
        for code, info in mappings.items()
        if str(code).strip()
    }
    with open(config_path, "w", encoding="utf-8") as f:
        yaml.dump(config, f, allow_unicode=True, sort_keys=False)
    return config


def resolve_optimizer_display(bi_code: str, mappings: dict[str, dict[str, str]]) -> str:
    code = str(bi_code or "").strip()
    if not code:
        return ""
    info = mappings.get(code, {})
    return info.get("display_name") or code


def resolve_optimizer_open_id(bi_code: str, mappings: dict[str, dict[str, str]]) -> str:
    code = str(bi_code or "").strip()
    if not code:
        return ""
    return mappings.get(code, {}).get("open_id", "")


def format_optimizer_for_feishu(
    bi_code: str,
    mappings: dict[str, dict[str, str]],
    field_type: int,
    *,
    mention: bool = True,
) -> Any:
    """
    将 BI 缩写转为飞书字段值。
    - mention=True 且人员字段(type 11)：[{"id": open_id}] 实现 @ 效果
    - 否则：优先 display_name，否则缩写（纯文本）
    """
    open_id = resolve_optimizer_open_id(bi_code, mappings)
    display = resolve_optimizer_display(bi_code, mappings)

    if mention and field_type == 11 and open_id:
        return [{"id": open_id}]
    return display or bi_code


def format_group_optimizers_for_feishu(
    bi_codes: list[str],
    mappings: dict[str, dict[str, str]],
    field_type: int,
    *,
    mention: bool = True,
) -> Any:
    """
    将组内全部 BI 缩写转为飞书优化师字段值。
    - mention=True 且人员字段(type 11)：[{"id": open_id}, ...] @ 全组
    - 否则：显示名或缩写，用「、」连接
    """
    codes = [str(c).strip() for c in bi_codes if str(c).strip()]
    if not codes:
        return None

    if mention and field_type == 11:
        persons: list[dict[str, str]] = []
        seen: set[str] = set()
        for code in codes:
            open_id = resolve_optimizer_open_id(code, mappings)
            if open_id and open_id not in seen:
                persons.append({"id": open_id})
                seen.add(open_id)
        if persons:
            return persons

    displays = [resolve_optimizer_display(c, mappings) or c for c in codes]
    return "、".join(displays)


def apply_mappings_to_proposals(
    proposals: list[dict[str, Any]],
    mappings: dict[str, dict[str, str]],
) -> list[dict[str, Any]]:
    """为分配结果附加飞书写入用的显示名与 open_id。"""
    enriched = []
    for item in proposals:
        copy = dict(item)
        group_members = item.get("group_members") or []
        if group_members:
            copy["feishu_optimizer_display"] = "、".join(
                resolve_optimizer_display(m, mappings) or m for m in group_members
            )
            copy["feishu_optimizer_open_ids"] = [
                oid
                for m in group_members
                if (oid := resolve_optimizer_open_id(m, mappings))
            ]
            copy["bi_optimizer_codes"] = list(group_members)
        else:
            bi_code = item.get("suggested_optimizer") or item.get("optimizer") or ""
            copy["bi_optimizer_code"] = bi_code
            copy["feishu_optimizer_display"] = resolve_optimizer_display(bi_code, mappings)
            copy["feishu_optimizer_open_id"] = resolve_optimizer_open_id(bi_code, mappings)
        enriched.append(copy)
    return enriched
