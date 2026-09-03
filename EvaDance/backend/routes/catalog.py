"""平台功能目录 — 前期不做权限过滤，全部开放。"""

from __future__ import annotations

from fastapi import APIRouter, Query

router = APIRouter()

MODULES = [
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
]


@router.get("/modules")
def list_modules(category: str | None = Query(None)):
    items = MODULES
    if category:
        items = [m for m in items if m["category"] == category]
    return {"items": items, "auth_required": False}
