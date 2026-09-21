"""XMP 创意素材拉取插件。"""

from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.tools_xmp_creative.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="tools_xmp_creative",
        modules=[
            {
                "code": "xmp-creative",
                "name": "XMP 创意视频",
                "description": "拉取 XMP 素材库视频：ID、名称、设计师、海外发行1部文件夹与视频链接",
                "category": "tools",
                "status": "beta",
                "icon": "file",
                "route_path": "/tools/xmp-creative",
                "allowed": True,
            }
        ],
        routers=[
            RouterMount(router, prefix="/api/tools/xmp-creative", tags=["工具-XMP创意"]),
        ],
        agent_tools=[
            {
                "name": "xmp_creative.meta",
                "description": "查看 XMP 创意工具配置与近期拉取任务",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/xmp-creative/meta"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "xmp_creative.crawl",
                "description": "拉取 XMP 素材库视频的 id、名称与视频链接",
                "risk": "write",
                "http": {"method": "POST", "path": "/api/tools/xmp-creative/crawl"},
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "video_only": {"type": "boolean"},
                        "folder_type": {"type": "integer", "description": "1我的 2企业"},
                        "start_date": {"type": "string"},
                        "end_date": {"type": "string"},
                        "lookback_days": {"type": "integer"},
                        "folder_ids": {
                            "type": "array",
                            "items": {"type": "integer"},
                            "description": "Open API folder_id，服务端过滤",
                        },
                        "folder_name_contains": {
                            "type": "string",
                            "description": "兼容旧参数；现用 folder_ids",
                        },
                    },
                },
            },
            {
                "name": "xmp_creative.list_jobs",
                "description": "列出 XMP 创意拉取任务",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/xmp-creative/jobs"},
                "args_schema": {
                    "type": "object",
                    "properties": {"limit": {"type": "integer"}},
                },
            },
        ],
    )
