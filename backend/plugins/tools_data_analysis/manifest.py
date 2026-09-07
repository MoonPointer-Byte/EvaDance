from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.tools_data_analysis.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="tools_data_analysis",
        modules=[
            {
                "code": "data-analysis",
                "name": "数据分析",
                "description": "抓取指定 Satori 仪表盘入库，日更校验并保持平台数据最新",
                "category": "tools",
                "status": "ready",
                "icon": "database",
                "route_path": "/tools/data-analysis",
                "allowed": True,
            }
        ],
        routers=[
            RouterMount(router, prefix="/api/tools/data-analysis", tags=["工具-数据分析"]),
        ],
        agent_tools=[
            {
                "name": "data_analysis.meta",
                "description": "查看数据分析工具状态：数据源、上次同步、行数、是否最新。",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/data-analysis/meta"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "data_analysis.sync",
                "description": (
                    "从 Satori 仪表盘抓取数据并写入平台数据库；"
                    "若与库中一致则跳过写入，否则更新。force=true 强制重写。"
                ),
                "risk": "read",
                "http": {"method": "POST", "path": "/api/tools/data-analysis/sync"},
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "force": {"type": "boolean"},
                        "start_date": {"type": "string"},
                        "end_date": {"type": "string"},
                    },
                },
            },
            {
                "name": "data_analysis.update_source",
                "description": "修改数据分析数据源：名称、看板 URL、同步 Cron、启用状态。不可改 code/fact_table。",
                "risk": "write",
                "http": {"method": "PATCH", "path": "/api/tools/data-analysis/sources/{source_code}"},
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "source_code": {"type": "string"},
                        "name": {"type": "string"},
                        "dashboard_url": {"type": "string"},
                        "sync_cron": {"type": "string"},
                        "enabled": {"type": "boolean"},
                    },
                    "required": ["source_code"],
                },
            },
            {
                "name": "data_analysis.preview",
                "description": "预览数据分析库中最近若干行。",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/data-analysis/preview"},
                "args_schema": {
                    "type": "object",
                    "properties": {"limit": {"type": "integer"}},
                },
            },
        ],
    )
