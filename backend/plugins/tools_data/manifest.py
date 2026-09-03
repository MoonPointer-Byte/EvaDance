"""BI / 飞书 / CSV 工具目录与 API。"""

from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.routes import tools


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="tools_data",
        modules=[
            {
                "code": "bi-scraper",
                "name": "BI 数据抓取",
                "description": "从 Satori BI 系统自动抓取报表数据",
                "category": "tools",
                "status": "ready",
                "icon": "database",
                "route_path": "/tools/bi-scraper",
                "allowed": True,
            },
            {
                "code": "feishu-scraper",
                "name": "飞书数据抓取",
                "description": "同步飞书多维表格数据到本地",
                "category": "tools",
                "status": "ready",
                "icon": "cloud",
                "route_path": "/tools/feishu-scraper",
                "allowed": True,
            },
            {
                "code": "csv-viewer",
                "name": "CSV 预览器",
                "description": "在线预览 CSV（后续接入）",
                "category": "tools",
                "status": "beta",
                "icon": "file",
                "route_path": "/tools/csv-viewer",
                "allowed": True,
            },
        ],
        routers=[
            RouterMount(tools.router, prefix="/api/tools", tags=["工具"]),
        ],
    )
