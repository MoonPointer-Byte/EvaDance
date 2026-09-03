"""优化师分配自动化。"""

from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.routes import assignment, optimizer_mapping


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="automation_assignment",
        modules=[
            {
                "code": "assignment",
                "name": "分配规则引擎",
                "description": "按规则自动分配优化师权重与比例",
                "category": "automation",
                "status": "ready",
                "icon": "shuffle",
                "route_path": "/automation/assignment",
                "allowed": True,
            },
            {
                "code": "scheduler",
                "name": "定时任务调度",
                "description": "配置 Cron 表达式定时执行流水线（规划中）",
                "category": "automation",
                "status": "beta",
                "icon": "clock",
                "route_path": "/automation/scheduler",
                "allowed": True,
            },
        ],
        routers=[
            RouterMount(assignment.router, prefix="/api/assignment", tags=["优化师分配"]),
            RouterMount(
                optimizer_mapping.router,
                prefix="/api/assignment/optimizer-mappings",
                tags=["优化师映射"],
            ),
        ],
        agent_tools=[
            {
                "name": "assignment.analyze",
                "description": "运行优化师分配分析（不写飞书）",
                "risk": "read",
                "http": {"method": "POST", "path": "/api/assignment/analyze"},
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "assignment_date": {
                            "type": "string",
                            "description": "分配日期 YYYY-MM-DD",
                        },
                        "strategy": {
                            "type": "string",
                            "description": "optimizer_weight 或 revenue_share",
                        },
                    },
                },
            },
            {
                "name": "assignment.preview_write",
                "description": "预览写回飞书内容（不实际写入）",
                "risk": "read",
                "http": {"method": "POST", "path": "/api/assignment/preview-write"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "assignment.apply",
                "description": "确认后将分配结果写回飞书",
                "risk": "write",
                "http": {"method": "POST", "path": "/api/assignment/apply"},
                "args_schema": {"type": "object", "properties": {}},
            },
        ],
    )
