"""字幕提取插件声明。"""

from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.tools_subtitle_extract.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="tools_subtitle_extract",
        modules=[
            {
                "code": "subtitle-extract",
                "name": "字幕提取",
                "description": "音视频 ASR 转写，生成并存储 SRT / VTT 字幕",
                "category": "tools",
                "status": "ready",
                "icon": "file",
                "route_path": "/tools/subtitle-extract",
                "allowed": True,
            }
        ],
        routers=[
            RouterMount(router, prefix="/api/tools/subtitle-extract", tags=["工具-字幕提取"]),
        ],
        agent_tools=[
            {
                "name": "subtitle_extract.meta",
                "description": "查看字幕提取工具配置、ffmpeg 状态与近期转写任务",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/subtitle-extract/meta"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "subtitle_extract.list_jobs",
                "description": "列出近期字幕提取任务",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/subtitle-extract/jobs"},
                "args_schema": {
                    "type": "object",
                    "properties": {"limit": {"type": "integer"}},
                },
            },
            {
                "name": "subtitle_extract.get_job",
                "description": "读取某个字幕提取任务的正文与字幕预览",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/subtitle-extract/jobs/{job_id}"},
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "job_id": {"type": "string", "description": "任务 ID"},
                    },
                    "required": ["job_id"],
                },
            },
        ],
    )
