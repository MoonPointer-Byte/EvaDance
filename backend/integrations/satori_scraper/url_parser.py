"""从 Satori BI 仪表盘 URL 解析配置参数。"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs, urlparse


def parse_dashboard_url(url: str) -> dict[str, Any]:
    """
    解析 Satori BI 仪表盘 URL，提取 group_id、dashboard_id 和筛选参数。

    URL 格式:
        https://satori-bi.shortswave.com/dashboard_group/{group_id}/{dashboard_id}?p_xxx=...

    查询参数规则:
        - p_ 前缀表示 dashboard 级别筛选，传给 API 时去掉 p_
        - p_appcode / p_copyright: JSON 数组字符串，如 '["A1177","A1181"]'
        - p_cycle: 枚举字符串，如 "累计"、"天"
        - p_daterange: 预设值(d_last_week) 或自定义(2026-08-25--2026-08-26)
    """
    parsed = urlparse(url)
    base_url = f"{parsed.scheme}://{parsed.netloc}"

    # /dashboard_group/11/116
    path_parts = [p for p in parsed.path.strip("/").split("/") if p]
    if len(path_parts) < 3 or path_parts[0] != "dashboard_group":
        raise ValueError(f"无法识别的 URL 路径: {parsed.path}")

    group_id = int(path_parts[1])
    dashboard_id = int(path_parts[2])

    filters: dict[str, Any] = {}
    for key, values in parse_qs(parsed.query).items():
        if not key.startswith("p_"):
            continue
        param_name = key[2:]  # 去掉 p_ 前缀
        raw = values[0]
        filters[param_name] = _parse_param_value(param_name, raw)

    return {
        "base_url": base_url,
        "group_id": group_id,
        "dashboard_id": dashboard_id,
        "filters": filters,
    }


def _parse_param_value(name: str, raw: str) -> Any:
    """解析单个 URL 参数值。"""
    # JSON 数组: ["A1177","A1181"]
    if raw.startswith("["):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass

    return raw


def resolve_daterange(value: Any) -> dict[str, str] | Any:
    """
    将 daterange 参数转为 API 所需的 {start, end} 格式。

    支持:
        - dict: 直接返回
        - 预设: d_last_week, d_this_month, d_today 等
        - 自定义: "2026-08-25--2026-08-26" (双横线分隔)
    """
    if isinstance(value, dict):
        return value

    if not isinstance(value, str):
        return value

    # 自定义日期范围: YYYY-MM-DD--YYYY-MM-DD
    custom_match = re.match(r"^(\d{4}-\d{2}-\d{2})--(\d{4}-\d{2}-\d{2})$", value)
    if custom_match:
        return {"start": custom_match.group(1), "end": custom_match.group(2)}

    # 预设值由 scraper 模块处理
    return value
