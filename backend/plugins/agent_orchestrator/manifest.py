"""平台编排 Agent（方案 A → B）。"""

from __future__ import annotations

from backend.plugins.agent_orchestrator.routes import router
from backend.plugins.registry import PluginManifest, RouterMount


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="agent_orchestrator",
        modules=[
            {
                "code": "platform-agent",
                "name": "平台 Agent",
                "description": "LLM/规则规划 + 受控执行；写飞书需确认",
                "category": "agent",
                "status": "beta",
                "icon": "cpu",
                "route_path": "/agent",
                "allowed": True,
            },
        ],
        routers=[
            RouterMount(router, prefix="/api/agent", tags=["Agent"]),
        ],
        agent_tools=[
            {
                "name": "resources.automation_sessions",
                "description": "列出自动化（优化师分配）历史会话与资源摘要",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/resources/automation"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "resources.tools_files",
                "description": "列出工具侧已落盘的 BI/飞书数据文件",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/resources/tools"},
                "args_schema": {"type": "object", "properties": {}},
            },
        ],
    )
