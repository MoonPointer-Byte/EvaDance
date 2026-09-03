"""Agent 类功能占位（后续由负责人在本包扩展）。"""

from __future__ import annotations

from backend.plugins.registry import PluginManifest


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="agent_assign",
        modules=[
            {
                "code": "assign-agent",
                "name": "分配 Agent",
                "description": "AI 辅助分析数据并生成分配建议（规划中）",
                "category": "agent",
                "status": "new",
                "icon": "cpu",
                "route_path": "/agent",
                "allowed": True,
            },
        ],
        routers=[],
    )
