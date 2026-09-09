from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.automation_promo_highlight.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="automation_promo_highlight",
        modules=[
            {
                "code": "promo-highlight",
                "name": "宣传片精彩集锦",
                "description": "分析视频高光并自动调用剪辑工具生成宣传片",
                "category": "automation",
                "status": "test",
                "icon": "spark",
                "route_path": "/automation/promo-highlight",
                "allowed": True,
            }
        ],
        routers=[
            RouterMount(router, prefix="/api/automation/promo-highlight", tags=["自动化-宣传片精彩集锦"]),
        ],
        agent_tools=[
            {
                "name": "promo_highlight.meta",
                "description": "查看宣传片精彩集锦模块状态、默认参数与最近任务。",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/automation/promo-highlight/meta"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "promo_highlight.list_jobs",
                "description": "列出宣传片精彩集锦任务。",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/automation/promo-highlight/jobs"},
                "args_schema": {
                    "type": "object",
                    "properties": {"limit": {"type": "integer"}},
                },
            },
            {
                "name": "promo_highlight.get_job",
                "description": "查看某个宣传片任务状态、高光片段与成片信息。",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/automation/promo-highlight/jobs/{job_id}"},
                "args_schema": {
                    "type": "object",
                    "required": ["job_id"],
                    "properties": {"job_id": {"type": "string"}},
                },
            },
            {
                "name": "promo_highlight.get_brief",
                "description": "获取任务的 Video Brief（ASR/切镜/候选镜头），供理解视频后排片。",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/automation/promo-highlight/jobs/{job_id}/brief"},
                "args_schema": {
                    "type": "object",
                    "required": ["job_id"],
                    "properties": {"job_id": {"type": "string"}},
                },
            },
            {
                "name": "promo_highlight.apply_plan",
                "description": "提交 Edit Plan（clips 列表）写入高光并进入待确认。写操作需确认。",
                "risk": "write",
                "http": {"method": "POST", "path": "/api/automation/promo-highlight/jobs/{job_id}/plan"},
                "args_schema": {
                    "type": "object",
                    "required": ["job_id", "plan"],
                    "properties": {
                        "job_id": {"type": "string"},
                        "plan": {
                            "type": "object",
                            "properties": {
                                "goal": {"type": "string"},
                                "title_text": {"type": "string"},
                                "clips": {"type": "array"},
                            },
                        },
                    },
                },
            },
            {
                "name": "promo_highlight.confirm",
                "description": "确认高光片段并调用视频剪辑导出宣传片。可传 highlights 覆盖。写操作需确认。",
                "risk": "write",
                "http": {"method": "POST", "path": "/api/automation/promo-highlight/jobs/{job_id}/confirm"},
                "args_schema": {
                    "type": "object",
                    "required": ["job_id"],
                    "properties": {
                        "job_id": {"type": "string"},
                        "highlights": {"type": "array"},
                    },
                },
            },
        ],
    )
