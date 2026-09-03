"""解析飞书多维表格 / 知识库 URL。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse


def parse_bitable_url(url: str) -> dict[str, Any]:
    """
    解析飞书多维表格 URL。

    示例:
        https://webeye.feishu.cn/base/WMJLbuODcaI1i8sz2ABcgrVAnKd?table=tblC3rVfRM2eYIhr&view=vewGyMTIGj
    """
    parsed = urlparse(url)
    path_parts = [p for p in parsed.path.strip("/").split("/") if p]

    if len(path_parts) >= 2 and path_parts[0] == "wiki":
        return {
            "source_type": "wiki",
            "wiki_token": path_parts[1],
            "base_url": f"{parsed.scheme}://{parsed.netloc}",
        }

    app_token = None
    if len(path_parts) >= 2 and path_parts[0] == "base":
        app_token = path_parts[1]
    elif len(path_parts) >= 1:
        match = re.search(r"([A-Za-z0-9]+)$", path_parts[-1])
        if match:
            app_token = match.group(1)

    if not app_token:
        raise ValueError(f"无法从 URL 解析 app_token: {url}")

    query = parse_qs(parsed.query)
    table_id = query.get("table", [None])[0]
    view_id = query.get("view", [None])[0]

    result: dict[str, Any] = {
        "source_type": "base",
        "app_token": app_token,
        "table_id": table_id,
        "view_id": view_id,
        "base_url": f"{parsed.scheme}://{parsed.netloc}",
    }
    if not table_id:
        result["need_list_tables"] = True
    return result


def parse_feishu_url(url: str) -> dict[str, Any]:
    """统一解析飞书 base 或 wiki URL。"""
    return parse_bitable_url(url)
