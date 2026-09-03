"""飞书多维表格数据回填。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd

from .client import FeishuClient
from .scraper import DEFAULT_CONFIG_PATH, flatten_field_value, get_feishu_config
from .settings import load_config

logger = logging.getLogger(__name__)


def _normalize_key(value: Any) -> str:
    return str(value or "").strip().lower()


def _to_feishu_value(value: Any, field_type: int | None = None) -> Any:
    """将 Python 值转为飞书 API 可接受的字段值。"""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, str) and value.strip() == "":
        return None
    if field_type == 2:  # 数字
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    return value


def build_field_type_map(fields_meta: list[dict[str, Any]]) -> dict[str, int]:
    return {f["field_name"]: f.get("type", 1) for f in fields_meta if f.get("field_name")}


def dataframe_to_feishu_records(
    df: pd.DataFrame,
    column_mapping: dict[str, str],
    field_types: dict[str, int],
    *,
    skip_total: bool = True,
) -> list[dict[str, Any]]:
    """将 DataFrame 行转为飞书 fields 字典列表。"""
    records = []
    for _, row in df.iterrows():
        if skip_total:
            date_val = row.get("日期", "")
            optimizer = row.get("优化师", "")
            if _normalize_key(date_val) == "total" or (
                pd.isna(optimizer) or str(optimizer).strip() == ""
            ) and _normalize_key(date_val) == "total":
                continue
            if _normalize_key(str(date_val)) == "total":
                continue

        fields: dict[str, Any] = {}
        for src_col, feishu_field in column_mapping.items():
            if src_col not in row.index or not feishu_field:
                continue
            val = _to_feishu_value(row[src_col], field_types.get(feishu_field))
            if val is not None:
                fields[feishu_field] = val
        if fields:
            records.append(fields)
    return records


def suggest_column_mapping(
    source_columns: list[str],
    feishu_fields: list[dict[str, Any]],
) -> dict[str, str]:
    """根据列名自动建议字段映射。"""
    feishu_names = [f["field_name"] for f in feishu_fields]
    norm_feishu = {_normalize_key(n): n for n in feishu_names}
    mapping: dict[str, str] = {}
    for col in source_columns:
        norm = _normalize_key(col)
        if norm in norm_feishu:
            mapping[col] = norm_feishu[norm]
        elif col in feishu_names:
            mapping[col] = col
    return mapping


def writeback_dataframe(
    df: pd.DataFrame,
    column_mapping: dict[str, str],
    config_path: str = DEFAULT_CONFIG_PATH,
    mode: str = "append",
    match_keys: list[str] | None = None,
) -> dict[str, Any]:
    """
    将 DataFrame 回填到飞书多维表格。

    Args:
        df: 源数据
        column_mapping: {源列名: 飞书字段名}
        mode: append（追加）| upsert（按 match_keys 更新或新增）
        match_keys: upsert 时的匹配字段（飞书字段名列表）
    """
    config = load_config(config_path)
    feishu_cfg = get_feishu_config(config)
    client = FeishuClient(feishu_cfg["app_id"], feishu_cfg["app_secret"])

    fields_meta = client.list_fields(feishu_cfg["app_token"], feishu_cfg["table_id"])
    field_types = build_field_type_map(fields_meta)

    new_records = dataframe_to_feishu_records(df, column_mapping, field_types)

    if mode == "append":
        created = client.batch_create_records(
            feishu_cfg["app_token"],
            feishu_cfg["table_id"],
            new_records,
        )
        return {"mode": "append", "created": len(created), "updated": 0}

    if mode == "upsert":
        match_keys = match_keys or []
        if not match_keys:
            raise ValueError("upsert 模式需要指定 match_keys")

        existing = client.list_records(
            feishu_cfg["app_token"],
            feishu_cfg["table_id"],
            view_id=feishu_cfg.get("view_id"),
        )

        index: dict[tuple[str, ...], str] = {}
        for rec in existing:
            fields = rec.get("fields", {})
            key = tuple(_normalize_key(flatten_field_value(fields.get(k))) for k in match_keys)
            if any(key):
                index[key] = rec["record_id"]

        to_create: list[dict[str, Any]] = []
        to_update: list[dict[str, Any]] = []

        for fields in new_records:
            key = tuple(_normalize_key(flatten_field_value(fields.get(k))) for k in match_keys)
            record_id = index.get(key)
            if record_id:
                to_update.append({"record_id": record_id, "fields": fields})
            else:
                to_create.append(fields)

        created_count = 0
        updated_count = 0
        if to_create:
            created = client.batch_create_records(
                feishu_cfg["app_token"],
                feishu_cfg["table_id"],
                to_create,
            )
            created_count = len(created)
        if to_update:
            updated = client.batch_update_records(
                feishu_cfg["app_token"],
                feishu_cfg["table_id"],
                to_update,
            )
            updated_count = len(updated)

        return {
            "mode": "upsert",
            "created": created_count,
            "updated": updated_count,
            "match_keys": match_keys,
        }

    raise ValueError(f"不支持的回填模式: {mode}")


def writeback_from_csv(
    csv_path: str | Path,
    column_mapping: dict[str, str],
    config_path: str = DEFAULT_CONFIG_PATH,
    mode: str = "append",
    match_keys: list[str] | None = None,
) -> dict[str, Any]:
    df = pd.read_csv(csv_path)
    return writeback_dataframe(df, column_mapping, config_path, mode, match_keys)
