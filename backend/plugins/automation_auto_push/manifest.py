from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.automation_auto_push.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="automation_auto_push",
        modules=[
            {
                "code": "auto-push",
                "name": "自动推送",
                "description": "按规则将数据分析结果定时推送到飞书指定用户",
                "category": "automation",
                "status": "ready",
                "icon": "cloud",
                "route_path": "/automation/auto-push",
                "allowed": True,
            }
        ],
        routers=[
            RouterMount(router, prefix="/api/automation/auto-push", tags=["自动化-自动推送"]),
        ],
        agent_tools=[
            {
                "name": "auto_push.meta",
                "description": "查看自动推送规则：接收人、Cron、上次推送状态。",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/automation/auto-push/meta"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "auto_push.preview",
                "description": "预览将要推送的飞书消息内容（不发送）。",
                "risk": "read",
                "http": {"method": "POST", "path": "/api/automation/auto-push/preview"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "auto_push.run",
                "description": "立即按规则推送到飞书用户。dry_run=true 只预览。写操作需确认。",
                "risk": "write",
                "http": {"method": "POST", "path": "/api/automation/auto-push/run"},
                "args_schema": {
                    "type": "object",
                    "properties": {"dry_run": {"type": "boolean"}},
                },
            },
        ],
    )
