"""数据抓取与解析逻辑"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from .client import SatoriClient
from .file_manager import build_date_subdir, save_dataframe as save_dataframe_to_disk
from .url_parser import parse_dashboard_url, resolve_daterange as parse_daterange

logger = logging.getLogger(__name__)

# 需要抓取的字段及其可能的列名别名
DEFAULT_TARGET_COLUMNS = ["日期", "优化师", "消耗", "首日收入", "ROI0", "GP1"]

COLUMN_ALIASES: dict[str, list[str]] = {
    "日期": ["日期", "date", "dt", "day", "统计日期", "数据日期"],
    "优化师": ["优化师", "优化", "optimizer", "投手", "负责人"],
    "消耗": ["消耗", "花费", "cost", "spend", "广告消耗", "投放消耗"],
    "首日收入": ["首日收入", "首日营收", "d0收入", "d0_revenue", "first_day_revenue"],
    "ROI0": ["ROI0", "roi0", "roi_0", "D0ROI", "d0_roi"],
    "GP1": ["GP1", "gp1", "GP_1", "毛利1"],
}

# Read-only discovery map for the business fields requested from Satori.  An
# absent match is deliberately returned as None; no business metric is guessed.
BUSINESS_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "spend": ("消耗", "spend", "cost", "consume", "expense", "total_spend"),
    "roi": ("ROI0", "ROI", "roi", "return_on_investment", "d0_roi"),
    "ipu": ("IPU", "ipu"),
    "ipu_episode": (
        "IPU对应集数",
        "episode",
        "episode_no",
        "episode_number",
        "chapter",
        "sequence",
        "集数",
    ),
    "first_delivery_date": (
        "最早投放日期",
        "launch_date",
        "first_spend_date",
        "first_delivery_date",
        "min_date",
    ),
    "delivery_days": ("投放天数", "delivery_days", "days_running", "running_days"),
}


def load_config(config_path: str) -> dict[str, Any]:
    import yaml

    with open(config_path, encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    try:
        from project_env import apply_env_overrides

        return apply_env_overrides(config)
    except ImportError:
        return config


def _normalize_filter_key(key: str) -> str:
    """将 URL 中的 p_xxx 形式转为查询参数名 xxx。"""
    return key[2:] if key.startswith("p_") else key


def _resolve_daterange(value: Any) -> Any:
    """将 daterange 参数转为 API 所需的 {start, end} 格式。"""
    # 先尝试 URL 自定义格式 (2026-08-25--2026-08-26)
    parsed = parse_daterange(value)
    if isinstance(parsed, dict):
        return parsed

    if not isinstance(value, str):
        return value

    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    presets: dict[str, tuple[datetime, datetime]] = {
        "d_today": (today, today),
        "d_yesterday": (today - timedelta(days=1), today - timedelta(days=1)),
        "d_last_7_days": (today - timedelta(days=6), today),
        # 近 14 天不含今天（与 Satori URL 预设同名）
        "d_last_14_days_exclude_today": (
            today - timedelta(days=14),
            today - timedelta(days=1),
        ),
        "d_last_week": (
            today - timedelta(days=today.weekday() + 7),
            today - timedelta(days=today.weekday() + 1),
        ),
        "d_this_week": (
            today - timedelta(days=today.weekday()),
            today,
        ),
        "d_last_30_days": (today - timedelta(days=29), today),
        "d_this_month": (today.replace(day=1), today),
        "d_last_month": (
            (today.replace(day=1) - timedelta(days=1)).replace(day=1),
            today.replace(day=1) - timedelta(days=1),
        ),
    }

    if value in presets:
        start, end = presets[value]
        return {"start": start.strftime("%Y-%m-%d"), "end": end.strftime("%Y-%m-%d")}

    return value


def build_query_parameters(
    page_params: list[dict[str, Any]],
    filters: dict[str, Any],
    query_param_defs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    将 config 中的 filters 映射为查询参数。
    page_params 来自 /api/page/{id}/parameter；query_param_defs 来自 visualization.query.options.parameters。

    注意：不同看板日期参数名不一致（如 DateRange vs daterange），不可一律改名为 DateRange。
    """
    result: dict[str, Any] = {}

    # 使用默认参数集（is_default=True）作为基础
    default_set = next((p for p in page_params if p.get("is_default")), None)
    if default_set and "parameters" in default_set:
        result.update(default_set["parameters"])

    # 查询自身默认参数（多数仪表盘 page_params 为空，真正定义在 query.options）
    date_param_names: list[str] = []
    known_names: set[str] = set()
    if query_param_defs:
        for pdef in query_param_defs:
            name = pdef.get("name")
            if not name:
                continue
            known_names.add(str(name))
            if str(pdef.get("type") or "").lower() in {"date-range", "daterange", "date_range"}:
                date_param_names.append(str(name))
            if "value" in pdef and name not in result:
                result[name] = pdef.get("value")

    # 先写入非日期筛选
    pending_date_value: Any = None
    for filter_key, filter_value in filters.items():
        key = _normalize_filter_key(filter_key)
        if key.lower() in {"daterange", "date-range", "date_range"} or key == "DateRange":
            pending_date_value = _resolve_daterange(filter_value)
            continue
        result[key] = filter_value

    if pending_date_value is not None:
        # 优先写入查询定义里的 date-range 参数名；否则保留调用方常用的 DateRange
        targets = date_param_names or ["DateRange"]
        for t in targets:
            result[t] = pending_date_value
        # 去掉其它日期别名，避免同时传 DateRange + daterange 导致 400/空结果
        aliases = {"DateRange", "daterange", "date-range", "date_range", "Date-Range"}
        for alias in list(result.keys()):
            if alias in aliases and alias not in targets:
                result.pop(alias, None)

    # 若已知查询参数名，去掉明显无关的键（保留已知 + 常见全局项）
    if known_names:
        keep = set(known_names)
        result = {k: v for k, v in result.items() if k in keep}

    return result


def _query_param_defs_from_dashboard(
    dashboard: dict[str, Any],
    query_id: int,
) -> list[dict[str, Any]]:
    for widget in dashboard.get("widgets") or []:
        visualization = widget.get("visualization") or {}
        query = visualization.get("query") or {}
        if not isinstance(query, dict):
            continue
        if query.get("id") != query_id:
            continue
        options = query.get("options") or {}
        params = options.get("parameters") if isinstance(options, dict) else None
        return list(params) if isinstance(params, list) else []
    return []


def _normalize_col(name: str) -> str:
    return re.sub(r"\s+", "", str(name)).lower()


def map_business_fields(available: list[str]) -> dict[str, str | None]:
    """Map known raw response columns without deriving or inventing fields."""
    normalized = {_normalize_col(column): column for column in available}
    return {
        business: next(
            (
                normalized[_normalize_col(alias)]
                for alias in aliases
                if _normalize_col(alias) in normalized
            ),
            None,
        )
        for business, aliases in BUSINESS_FIELD_ALIASES.items()
    }


def match_columns(
    available: list[str],
    targets: list[str],
) -> dict[str, str]:
    """将目标字段名映射到实际列名。"""
    mapping: dict[str, str] = {}
    norm_available = {_normalize_col(c): c for c in available}

    for target in targets:
        aliases = COLUMN_ALIASES.get(target, [target])
        found = False
        for alias in aliases:
            norm_alias = _normalize_col(alias)
            if norm_alias in norm_available:
                mapping[target] = norm_available[norm_alias]
                found = True
                break
            # 部分匹配
            for norm_col, orig_col in norm_available.items():
                if norm_alias in norm_col or norm_col in norm_alias:
                    mapping[target] = orig_col
                    found = True
                    break
            if found:
                break
        if not found:
            logger.warning("未找到字段: %s（可用列: %s）", target, available)

    return mapping


def parse_query_result(
    query_result: dict[str, Any],
    target_columns: list[str] | None,
) -> pd.DataFrame:
    """将 API 返回的 query_result 解析为 DataFrame。

    target_columns 为空 / 含 ``*`` / ``ALL`` 时返回全部列。
    """
    qr = query_result.get("query_result") or query_result
    data = qr.get("data", {})
    rows = data.get("rows", [])
    columns_meta = data.get("columns", [])

    want_all = (
        not target_columns
        or any(str(c).strip().upper() in {"*", "ALL", "全部"} for c in target_columns)
    )

    if not rows:
        logger.warning("查询结果为空")
        return pd.DataFrame(columns=[] if want_all else (target_columns or []))

    # 列名可能来自 columns 元数据或 rows 的 key
    if columns_meta:
        col_names = [c.get("name") or c.get("friendly_name", "") for c in columns_meta]
    else:
        col_names = list(rows[0].keys()) if rows else []

    df = pd.DataFrame(rows)

    # 重命名列（如果 rows 用的是内部名）
    if columns_meta and len(columns_meta) == len(df.columns):
        rename_map = {}
        for i, meta in enumerate(columns_meta):
            friendly = meta.get("friendly_name") or meta.get("name")
            if friendly and i < len(df.columns):
                rename_map[df.columns[i]] = friendly
        if rename_map:
            df = df.rename(columns=rename_map)

    if want_all:
        return df.copy()

    col_mapping = match_columns(list(df.columns), target_columns or [])
    selected = {target: col_mapping[target] for target in (target_columns or []) if target in col_mapping}

    if not selected:
        logger.error("没有匹配到任何目标字段，原始列: %s", list(df.columns))
        return pd.DataFrame(columns=target_columns or [])

    result_df = df[[selected[t] for t in selected]].copy()
    result_df.columns = list(selected.keys())
    return result_df


def find_table_widgets(dashboard: dict[str, Any]) -> list[dict[str, Any]]:
    """从仪表盘中找出包含表格数据的 widget。"""
    widgets = dashboard.get("widgets", [])
    table_widgets = []

    for widget in widgets:
        visualization = widget.get("visualization") or {}
        viz_type = visualization.get("type", "")
        query = visualization.get("query") or widget.get("query") or {}
        query_id = query.get("id") if isinstance(query, dict) else None

        if not query_id:
            # 有些 widget 的 query 嵌套更深
            options = visualization.get("options", {})
            if isinstance(options, dict):
                query_id = options.get("queryId")

        if query_id:
            table_widgets.append(
                {
                    "id": widget.get("id"),
                    "name": widget.get("name") or visualization.get("name", f"widget_{widget.get('id')}"),
                    "query_id": query_id,
                    "viz_type": viz_type,
                }
            )

    return table_widgets


def scrape_dashboard(
    client: SatoriClient,
    dashboard_id: int,
    filters: dict[str, Any],
    target_columns: list[str] | None = None,
    widget_index: int = 0,
) -> pd.DataFrame:
    """
    抓取指定仪表盘的数据。

    Args:
        client: 已登录的 API 客户端
        dashboard_id: 仪表盘 ID（URL 中的第二个数字，如 116）
        filters: 筛选参数
        target_columns: 需要提取的字段列表
        widget_index: 使用第几个 widget（默认第一个含 query 的）
    """
    target_columns = target_columns or DEFAULT_TARGET_COLUMNS

    logger.info("获取仪表盘 %s 信息...", dashboard_id)
    dashboard = client.get_dashboard(dashboard_id)
    logger.info("仪表盘名称: %s", dashboard.get("name", "未知"))

    widgets = find_table_widgets(dashboard)
    if not widgets:
        raise RuntimeError(f"仪表盘 {dashboard_id} 中未找到含查询的 widget")

    logger.info("找到 %d 个 widget: %s", len(widgets), [w["name"] for w in widgets])

    if widget_index >= len(widgets):
        logger.warning("widget_index=%s 超出范围，使用第一个", widget_index)
        widget_index = 0

    widget = widgets[widget_index]
    logger.info("使用 widget: %s (query_id=%s)", widget["name"], widget["query_id"])

    page_params = client.get_page_parameters(dashboard_id)
    query_defs = _query_param_defs_from_dashboard(dashboard, int(widget["query_id"]))
    query_params = build_query_parameters(page_params, filters, query_param_defs=query_defs)
    logger.info("查询参数: %s", query_params)

    raw = client.fetch_widget_data(widget["query_id"], query_params)
    if not raw:
        raise RuntimeError(f"查询 {widget['query_id']} 未返回数据")

    df = parse_query_result(raw, target_columns)
    logger.info("抓取到 %d 行数据", len(df))
    return df


def save_dataframe(
    df: pd.DataFrame,
    output_dir: str,
    filename_prefix: str,
    fmt: str = "csv",
    date_subdir: str | None = None,
    group_by_date: bool = False,
    group_by_run: bool = True,
    run_action: str = "爬取",
    run_meta: dict[str, Any] | None = None,
) -> Path:
    """保存 DataFrame 到文件（转发至 file_manager）。"""
    return save_dataframe_to_disk(
        df,
        output_dir=output_dir,
        filename_prefix=filename_prefix,
        fmt=fmt,
        date_subdir=date_subdir,
        group_by_date=group_by_date,
        group_by_run=group_by_run,
        run_action=run_action,
        run_meta=run_meta,
    )


def _extract_date_subdir(filters: dict[str, Any], output_cfg: dict[str, Any]) -> str | None:
    if not output_cfg.get("group_by_date", True):
        return None
    daterange = filters.get("daterange", {})
    if isinstance(daterange, dict):
        return build_date_subdir(daterange.get("start"), daterange.get("end"))
    resolved = _resolve_daterange(daterange)
    if isinstance(resolved, dict):
        return build_date_subdir(resolved.get("start"), resolved.get("end"))
    return build_date_subdir()


def merge_config_from_url(config: dict[str, Any]) -> dict[str, Any]:
    """若配置了 dashboard_url，从中解析并覆盖相关字段。"""
    url = config.get("dashboard_url")
    if not url:
        return config

    parsed = parse_dashboard_url(url)
    merged = {**config}
    merged.setdefault("base_url", parsed["base_url"])
    merged["group_id"] = parsed["group_id"]
    merged["dashboard_id"] = parsed["dashboard_id"]
    # URL 中的 filters 优先级高于手动配置
    merged["filters"] = {**config.get("filters", {}), **parsed["filters"]}
    return merged


def run_scrape(config_path: str = "config.yaml") -> Path | None:
    """执行一次完整抓取流程。"""
    config = merge_config_from_url(load_config(config_path))
    target_columns = config.get("target_columns", DEFAULT_TARGET_COLUMNS)
    output_cfg = config.get("output", {})
    filters = config.get("filters", {})

    session_cookie = (config.get("session_cookie") or "").strip() or None
    client = SatoriClient(config["base_url"], session_cookie=session_cookie)

    # 认证
    if session_cookie:
        if not client.verify_session():
            raise RuntimeError("session_cookie 无效，请重新从浏览器获取")
    else:
        client.login(config["email"], config["password"])

    df = scrape_dashboard(
        client=client,
        dashboard_id=config["dashboard_id"],
        filters=filters,
        target_columns=target_columns,
        widget_index=config.get("widget_index", 0),
    )

    if df.empty:
        logger.warning("抓取结果为空，未保存文件")
        return None

    if not output_cfg.get("persist_on_scrape", False):
        logger.info("persist_on_scrape=false，跳过落盘")
        return None

    return save_dataframe(
        df,
        output_dir=output_cfg.get("dir", "./data"),
        filename_prefix=output_cfg.get("filename_prefix", "satori_bi"),
        fmt=output_cfg.get("format", "csv"),
        date_subdir=_extract_date_subdir(filters, output_cfg),
        group_by_date=output_cfg.get("group_by_date", False),
        group_by_run=False,
        run_action="爬取",
        run_meta={
            "source": "satori_bi",
            "filters": filters,
            "rows": len(df),
        },
    )
