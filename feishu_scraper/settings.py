"""飞书配置读写。"""

from __future__ import annotations

from typing import Any

import yaml

DEFAULT_CONFIG_PATH = "config.yaml"


def load_config_raw(config_path: str = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """仅读取 YAML，不叠加 .env（用于写回配置文件，避免把密钥写进 yaml）。"""
    with open(config_path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_config(config_path: str = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    config = load_config_raw(config_path)
    try:
        from project_env import apply_env_overrides

        return apply_env_overrides(config)
    except ImportError:
        return config


def save_feishu_settings(
    config_path: str,
    *,
    label: str,
    bitable_url: str,
    app_id: str | None = None,
    app_secret: str | None = None,
    save_to_presets: bool = True,
) -> dict[str, Any]:
    """保存飞书文档标记和地址到配置文件。"""
    config = load_config_raw(config_path)
    feishu = config.setdefault("feishu", {})
    feishu["label"] = label.strip()
    feishu["bitable_url"] = bitable_url.strip()
    # 凭证只写入 .env；此处仅在显式传入且当前 yaml 无 env 托管时保留兼容写入
    if app_id and not feishu.get("app_id"):
        feishu["app_id"] = app_id
    if app_secret and not feishu.get("app_secret"):
        feishu["app_secret"] = app_secret

    if save_to_presets and label and bitable_url:
        presets = feishu.setdefault("saved_sources", [])
        updated = False
        for item in presets:
            if item.get("label") == label:
                item["url"] = bitable_url
                updated = True
                break
        if not updated:
            presets.append({"label": label, "url": bitable_url})

    with open(config_path, "w", encoding="utf-8") as f:
        yaml.dump(config, f, allow_unicode=True, sort_keys=False)
    return config


def save_write_preferences(
    config_path: str,
    *,
    enabled_fields: list[str] | None = None,
    empty_only: bool | None = None,
    field_bindings: dict[str, str] | None = None,
    optimizer_field: str | None = None,
    assignment_date_field: str | None = None,
    mention_optimizer: bool | None = None,
) -> dict[str, Any]:
    """保存字段写入偏好（仅有分析依据的字段可被启用）。"""
    config = load_config_raw(config_path)
    assignment = config.setdefault("assignment", {})
    existing = dict(assignment.get("write_preferences") or {})
    prefs = {
        "enabled_fields": (
            enabled_fields
            if enabled_fields is not None
            else list(existing.get("enabled_fields") or [])
        ),
        "empty_only": (
            empty_only if empty_only is not None else bool(existing.get("empty_only", True))
        ),
        "field_bindings": (
            field_bindings
            if field_bindings is not None
            else dict(existing.get("field_bindings") or {})
        ),
        "mention_optimizer": (
            bool(mention_optimizer)
            if mention_optimizer is not None
            else bool(existing.get("mention_optimizer", True))
        ),
    }
    assignment["write_preferences"] = prefs
    if optimizer_field:
        assignment["optimizer_field"] = optimizer_field
    if assignment_date_field is not None:
        assignment["assignment_date_field"] = assignment_date_field

    with open(config_path, "w", encoding="utf-8") as f:
        yaml.dump(config, f, allow_unicode=True, sort_keys=False)
    return config


def save_assignment_field_rules(
    config_path: str,
    field_rules: list[dict[str, Any]],
    *,
    optimizer_field: str | None = None,
    assignment_date_field: str | None = None,
) -> dict[str, Any]:
    """保存优化师分配字段写入规则。"""
    config = load_config_raw(config_path)
    assignment = config.setdefault("assignment", {})
    rules_dict: dict[str, dict[str, Any]] = {}
    for rule in field_rules:
        name = rule.get("field_name", "")
        if not name:
            continue
        rules_dict[name] = {
            k: rule[k]
            for k in ("writable", "write_mode", "value_source", "static_value", "lock_record")
            if k in rule
        }
    assignment["field_rules"] = rules_dict
    if optimizer_field:
        assignment["optimizer_field"] = optimizer_field
    if assignment_date_field is not None:
        assignment["assignment_date_field"] = assignment_date_field

    with open(config_path, "w", encoding="utf-8") as f:
        yaml.dump(config, f, allow_unicode=True, sort_keys=False)
    return config


def get_saved_feishu_sources(config: dict[str, Any]) -> list[dict[str, str]]:
    feishu = config.get("feishu", {})
    sources = feishu.get("saved_sources", [])
    current = {
        "label": feishu.get("label", "当前配置"),
        "url": feishu.get("bitable_url", ""),
    }
    if current["url"] and not any(s.get("label") == current["label"] for s in sources):
        return [current, *sources]
    return sources or ([current] if current["url"] else [])
