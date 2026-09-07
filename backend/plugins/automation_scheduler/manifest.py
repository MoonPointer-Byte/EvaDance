"""定时任务调度插件声明。"""

from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.automation_scheduler.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="automation_scheduler",
        modules=[
            {
                "code": "scheduler",
                "name": "定时任务调度",
                "description": "配置 Cron，定时执行数据分析同步 / 自动推送等流水线",
                "category": "automation",
                "status": "test",
                "icon": "clock",
                "route_path": "/automation/scheduler",
                "allowed": True,
            }
        ],
        routers=[
            RouterMount(router, prefix="/api/automation/scheduler", tags=["自动化-定时调度"]),
        ],
        agent_tools=[
            {
                "name": "scheduler.meta",
                "description": "查看自定义定时任务与平台已注册 job 列表",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/automation/scheduler/meta"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "scheduler.upsert_job",
                "description": "创建或更新一条自定义定时任务（流水线 + Cron）",
                "risk": "write",
                "http": {"method": "POST", "path": "/api/automation/scheduler/jobs"},
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string"},
                        "name": {"type": "string"},
                        "pipeline_kind": {
                            "type": "string",
                            "description": "heartbeat | data_analysis.sync | auto_push.run",
                        },
                        "cron_expr": {"type": "string"},
                        "enabled": {"type": "boolean"},
                        "args": {"type": "object"},
                    },
                    "required": ["code"],
                },
            },
            {
                "name": "scheduler.run_now",
                "description": "立即执行一条自定义定时任务",
                "risk": "write",
                "http": {"method": "POST", "path": "/api/automation/scheduler/jobs/{code}/run"},
                "args_schema": {
                    "type": "object",
                    "properties": {"code": {"type": "string"}},
                    "required": ["code"],
                },
            },
        ],
    )
