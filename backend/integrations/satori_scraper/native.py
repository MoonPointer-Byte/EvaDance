"""端原生剧目分配所需的 Satori BI 数据抓取。

该模块复用现有 SatoriClient 的登录与内部 JSON API，不爬取页面 DOM。
业务差异仅限 dashboard 参数、日期周期和必需列，避免复制 MINIS 的认证代码。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd

from .client import SatoriClient
from .scraper import (
    find_table_widgets,
    parse_query_result,
)
from .url_parser import parse_dashboard_url

NATIVE_REVENUE_COLUMNS = (
    "统计周期",
    "campaign_name",
    "drama_id",
    "消耗",
    "首日收入",
)
NATIVE_CUMULATIVE_COLUMNS = (*NATIVE_REVENUE_COLUMNS, "cn_title")
NATIVE_REVENUE_GROUPING = ("campaign_name", "drama_id")
NATIVE_CUMULATIVE_GROUPING = (
    "drama_id",
    "campaign_id",
    "campaign_name",
    "advertiser_name",
    "advertiser_id",
    "cn_title",
)


@dataclass(frozen=True)
class NativeScrapeResult:
    """端原生收入周期与累计周期的原始表格。"""

    revenue: pd.DataFrame
    cumulative: pd.DataFrame
    dashboard_id: int
    widget_index: int
    widget_name: str
    query_id: int
    revenue_period: dict[str, str]
    cumulative_period: dict[str, str]


def _period(start: str, end: str, label: str) -> dict[str, str]:
    try:
        start_date = date.fromisoformat(start)
        end_date = date.fromisoformat(end)
    except ValueError as exc:
        raise ValueError(f"{label}日期必须是 YYYY-MM-DD") from exc
    if start_date > end_date:
        raise ValueError(f"{label}开始日期不能晚于结束日期")
    return {"start": start, "end": end}


def _validate_columns(df: pd.DataFrame, required: tuple[str, ...], label: str) -> None:
    missing = [column for column in required if column not in df.columns]
    if missing:
        raise RuntimeError(f"{label}缺少端原生必需列: {', '.join(missing)}")


def _fetch_query(
    client: SatoriClient,
    query_id: int,
    parameters: dict[str, Any],
) -> pd.DataFrame:
    raw = client.fetch_widget_data(query_id, parameters)
    if not raw:
        raise RuntimeError(f"查询 {query_id} 未返回数据")
    if raw.get("status_code") not in (None, 200):
        data = raw.get("data")
        message = data.get("message") if isinstance(data, dict) else None
        raise RuntimeError(f"查询 {query_id} 失败: {message or raw.get('status_code')}")
    return parse_query_result(raw, ["*"])


def _query_parameter_names(dashboard: dict[str, Any]) -> dict[int, set[str]]:
    result: dict[int, set[str]] = {}
    for widget in dashboard.get("widgets", []):
        visualization = widget.get("visualization") or {}
        query = visualization.get("query") or widget.get("query") or {}
        if not isinstance(query, dict) or query.get("id") is None:
            continue
        definitions = (query.get("options") or {}).get("parameters") or []
        result[int(query["id"])] = {
            str(item["name"])
            for item in definitions
            if isinstance(item, dict) and item.get("name")
        }
    return result


def _parameters_for_query(
    base_filters: dict[str, Any],
    allowed_names: set[str],
    period_filter: str,
    period: dict[str, str],
    grouping: tuple[str, ...],
) -> dict[str, Any]:
    filters = base_filters if not allowed_names else {
        key: value for key, value in base_filters.items() if key in allowed_names
    }
    result = {**filters, period_filter: period, "分组依据": list(grouping)}
    return result if not allowed_names else {key: value for key, value in result.items() if key in allowed_names}


def scrape_native_allocation_data(
    client: SatoriClient,
    dashboard_url: str,
    *,
    revenue_start: str,
    revenue_end: str,
    cumulative_start: str,
    cumulative_end: str,
    period_filter: str = "DateRange",
    widget_index: int | None = None,
    revenue_grouping: tuple[str, ...] = NATIVE_REVENUE_GROUPING,
    cumulative_grouping: tuple[str, ...] = NATIVE_CUMULATIVE_GROUPING,
) -> NativeScrapeResult:
    """抓取端原生分配需要的两份原始数据。

    ``dashboard_url`` 应使用端原生 dashboard 136 的完整 URL，其中的固定
    筛选条件会全部保留。默认只覆盖 ``DateRange``；若仪表盘的日期
    参数名发生变化，由调用方显式传入 ``period_filter``。

    未传 ``widget_index`` 时，会按 dashboard widget 顺序寻找第一个具备端原生
    必需列的表格，因此不需要在代码中硬编码 query_id。
    """
    if not dashboard_url.strip():
        raise ValueError("dashboard_url 不得为空")
    if not period_filter.strip():
        raise ValueError("period_filter 不得为空")

    parsed = parse_dashboard_url(dashboard_url)
    dashboard_id = int(parsed["dashboard_id"])
    base_filters = dict(parsed["filters"])
    revenue_period = _period(revenue_start, revenue_end, "收入周期")
    cumulative_period = _period(cumulative_start, cumulative_end, "累计周期")
    dashboard = client.get_dashboard(dashboard_id)
    client.get_page_parameters(dashboard_id)  # 保留与通用爬虫相同的元数据读取链路
    widgets = find_table_widgets(dashboard)
    if not widgets:
        raise RuntimeError(f"仪表盘 {dashboard_id} 中未找到含查询的 widget")

    if widget_index is not None and not 0 <= widget_index < len(widgets):
        raise ValueError(f"widget_index={widget_index} 超出范围")
    candidate_indexes = [widget_index] if widget_index is not None else [
        index for index, widget in enumerate(widgets) if widget.get("viz_type") == "TABLE"
    ]
    parameter_names = _query_parameter_names(dashboard)

    selected_index: int | None = None
    selected_widget: dict[str, Any] | None = None
    revenue_df: pd.DataFrame | None = None
    missing_by_widget: list[str] = []
    for index in candidate_indexes:
        widget = widgets[index]
        query_id = int(widget["query_id"])
        allowed_names = parameter_names.get(query_id, set())
        if allowed_names and period_filter not in allowed_names:
            missing_by_widget.append(f"{index}:不支持{period_filter}")
            continue
        revenue_parameters = _parameters_for_query(
            base_filters,
            allowed_names,
            period_filter,
            revenue_period,
            revenue_grouping,
        )
        candidate = _fetch_query(client, query_id, revenue_parameters)
        missing = [column for column in NATIVE_REVENUE_COLUMNS if column not in candidate.columns]
        if not missing:
            selected_index = index
            selected_widget = widget
            revenue_df = candidate
            break
        missing_by_widget.append(f"{index}:{'/'.join(missing)}")

    if selected_index is None or selected_widget is None or revenue_df is None:
        detail = "; ".join(missing_by_widget)
        raise RuntimeError(f"仪表盘 {dashboard_id} 中未找到端原生数据表 ({detail})")

    query_id = int(selected_widget["query_id"])
    cumulative_parameters = _parameters_for_query(
        base_filters,
        parameter_names.get(query_id, set()),
        period_filter,
        cumulative_period,
        cumulative_grouping,
    )
    cumulative_df = _fetch_query(client, query_id, cumulative_parameters)
    _validate_columns(revenue_df, NATIVE_REVENUE_COLUMNS, "收入数据")
    _validate_columns(cumulative_df, NATIVE_CUMULATIVE_COLUMNS, "累计数据")

    return NativeScrapeResult(
        revenue=revenue_df,
        cumulative=cumulative_df,
        dashboard_id=dashboard_id,
        widget_index=selected_index,
        widget_name=str(selected_widget.get("name") or f"widget_{selected_index}"),
        query_id=query_id,
        revenue_period=revenue_period,
        cumulative_period=cumulative_period,
    )
