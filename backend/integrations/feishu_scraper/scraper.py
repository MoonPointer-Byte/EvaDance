"""飞书多维表格数据抓取与导出。"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from backend.integrations.satori_scraper.file_manager import build_date_subdir, save_dataframe

from .client import FeishuClient
from .settings import load_config
from .url_parser import parse_bitable_url

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = "config.yaml"


def get_feishu_config(config: dict[str, Any]) -> dict[str, Any]:
    feishu = dict(config.get("feishu", {}))
    if not feishu:
        raise ValueError("配置中缺少 feishu 部分，请在 config.yaml 中填写飞书相关配置")

    url = feishu.get("bitable_url") or feishu.get("wiki_url")
    if url:
        parsed = parse_bitable_url(url)
        feishu.update(parsed)

    if feishu.get("source_type") == "wiki":
        client = FeishuClient(feishu["app_id"], feishu["app_secret"])
        resolved = client.resolve_wiki_to_bitable(feishu["wiki_token"])
        feishu.update(resolved)
    elif feishu.get("need_list_tables") and feishu.get("app_token"):
        client = FeishuClient(feishu["app_id"], feishu["app_secret"])
        tables = client.list_tables(feishu["app_token"])
        if not tables:
            raise RuntimeError("多维表格中没有数据表")
        feishu["table_id"] = tables[0]["table_id"]

    required = ["app_id", "app_secret", "app_token", "table_id"]
    missing = [k for k in required if not feishu.get(k)]
    if missing:
        raise ValueError(f"飞书配置缺少必填项: {', '.join(missing)}")

    return feishu


def flatten_field_value(value: Any) -> Any:
    """将飞书字段值转为可写入 CSV 的格式。"""
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                parts.append(
                    item.get("text")
                    or item.get("name")
                    or item.get("email")
                    or str(item)
                )
            else:
                parts.append(str(item))
        return ", ".join(str(p) for p in parts if p)
    if isinstance(value, dict):
        if "text" in value:
            link = value.get("link")
            return f"{value['text']} ({link})" if link else value["text"]
        if "name" in value:
            return value["name"]
        if "link" in value:
            return value["link"]
        return str(value)
    return str(value)


def records_to_dataframe(
    records: list[dict[str, Any]],
    fields_meta: list[dict[str, Any]] | None = None,
) -> pd.DataFrame:
    """将飞书记录列表转为 DataFrame。"""
    if not records:
        columns = [f.get("field_name", "") for f in (fields_meta or []) if f.get("field_name")]
        return pd.DataFrame(columns=columns or None)

    rows = []
    all_keys: set[str] = set()

    for record in records:
        fields = record.get("fields", {})
        row = {k: flatten_field_value(v) for k, v in fields.items()}
        row["record_id"] = record.get("record_id", "")
        rows.append(row)
        all_keys.update(row.keys())

    # 按字段元数据排序列
    if fields_meta:
        ordered_cols = ["record_id"] + [
            f["field_name"] for f in fields_meta if f.get("field_name") in all_keys
        ]
        extra_cols = sorted(all_keys - set(ordered_cols))
        col_order = ordered_cols + extra_cols
    else:
        col_order = ["record_id"] + sorted(k for k in all_keys if k != "record_id")

    return pd.DataFrame(rows, columns=col_order)


def scrape_bitable(
    config_path: str = DEFAULT_CONFIG_PATH,
    *,
    persist: bool | None = None,
) -> tuple[pd.DataFrame, Path | None]:
    """抓取飞书多维表格。默认不在 data/ 落盘（仅分配时统一存储）。"""
    config = load_config(config_path)
    feishu_cfg = get_feishu_config(config)
    output_cfg = feishu_cfg.get("output", config.get("output", {}))

    client = FeishuClient(feishu_cfg["app_id"], feishu_cfg["app_secret"])
    fields_meta = client.list_fields(feishu_cfg["app_token"], feishu_cfg["table_id"])
    records = client.list_records(
        feishu_cfg["app_token"],
        feishu_cfg["table_id"],
        view_id=feishu_cfg.get("view_id"),
    )

    df = records_to_dataframe(records, fields_meta)
    if df.empty:
        logger.warning("飞书表格无数据")
        return df, None

    should_persist = persist if persist is not None else output_cfg.get("persist_on_scrape", False)
    if not should_persist:
        return df, None

    path = save_dataframe(
        df,
        output_dir=output_cfg.get("dir", "./data"),
        filename_prefix=output_cfg.get("filename_prefix", "feishu_bi"),
        fmt=output_cfg.get("format", "csv"),
        group_by_date=False,
        group_by_run=False,
        run_action="爬取",
        run_meta={
            "source": "feishu",
            "label": feishu_cfg.get("label"),
            "table_id": feishu_cfg.get("table_id"),
            "rows": len(df),
        },
    )
    return df, path


def list_field_names(config_path: str = DEFAULT_CONFIG_PATH) -> list[dict[str, str]]:
    """列出表格字段信息，用于调试。"""
    config = load_config(config_path)
    feishu_cfg = get_feishu_config(config)
    client = FeishuClient(feishu_cfg["app_id"], feishu_cfg["app_secret"])
    fields = client.list_fields(feishu_cfg["app_token"], feishu_cfg["table_id"])
    return [
        {
            "field_name": f.get("field_name", ""),
            "type": str(f.get("type", "")),
            "field_id": f.get("field_id", ""),
        }
        for f in fields
    ]
