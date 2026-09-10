"""Agent 可调用工具：由各插件 manifest.agent_tools 聚合；无声明时回退内置表。"""

from __future__ import annotations

from typing import Any, Literal

from backend.plugins.registry import load_manifests

Risk = Literal["read", "write", "destructive"]

# 平台壳资源（无独立业务插件时仍由编排器兜底）
_FALLBACK_TOOLS: list[dict[str, Any]] = [
    {
        "name": "resources.automation_sessions",
        "description": "列出自动化（优化师分配）历史会话与资源摘要",
        "risk": "read",
        "http": {"method": "GET", "path": "/api/resources/automation"},
        "args_schema": {"type": "object", "properties": {}},
        "plugin": "platform",
    },
    {
        "name": "resources.tools_files",
        "description": "列出工具侧已落盘的 BI/飞书数据文件",
        "risk": "read",
        "http": {"method": "GET", "path": "/api/resources/tools"},
        "args_schema": {"type": "object", "properties": {}},
        "plugin": "platform",
    },
]


def _normalize_tool(raw: dict[str, Any], plugin_id: str) -> dict[str, Any] | None:
    name = str(raw.get("name") or "").strip()
    if not name:
        return None
    risk = raw.get("risk") or "read"
    if risk not in ("read", "write", "destructive"):
        risk = "read"
    return {
        "name": name,
        "description": str(raw.get("description") or name),
        "risk": risk,
        "http": raw.get("http") if isinstance(raw.get("http"), dict) else {},
        "args_schema": raw.get("args_schema")
        if isinstance(raw.get("args_schema"), dict)
        else {"type": "object", "properties": {}},
        "plugin": plugin_id,
    }


def collect_agent_tools() -> list[dict[str, Any]]:
    """扫描所有插件的 agent_tools；若全空则回退平台兜底表。"""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for manifest in load_manifests():
        for raw in manifest.agent_tools or []:
            if not isinstance(raw, dict):
                continue
            tool = _normalize_tool(raw, manifest.id)
            if not tool or tool["name"] in seen:
                continue
            seen.add(tool["name"])
            items.append(tool)
    if not items:
        return list(_FALLBACK_TOOLS)
    # 保证资源类工具始终可用（平台壳）
    for fb in _FALLBACK_TOOLS:
        if fb["name"] not in seen:
            items.append(dict(fb))
            seen.add(fb["name"])
    return items


def list_tools() -> list[dict[str, Any]]:
    return collect_agent_tools()


def get_tool(name: str) -> dict[str, Any] | None:
    for t in list_tools():
        if t["name"] == name:
            return t
    return None


# 本地落盘/渲染类写操作：Agent 内自动执行，不弹「写飞书」确认
_AUTO_WRITE_PREFIXES = (
    "video_edit.",
)


def requires_write_confirmation(name: str, risk: str | None = None) -> bool:
    """是否需要用户确认后再执行。飞书/调度等外部写操作要确认；本地剪辑工程不确认。"""
    r = risk
    if r is None:
        meta = get_tool(name)
        r = str((meta or {}).get("risk") or "read")
    if r not in ("write", "destructive"):
        return False
    n = (name or "").strip()
    return not any(n.startswith(p) for p in _AUTO_WRITE_PREFIXES)
