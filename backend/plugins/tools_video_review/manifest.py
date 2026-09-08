"""视频审核插件声明。"""

from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.tools_video_review.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="tools_video_review",
        modules=[
            {
                "code": "video-review",
                "name": "视频审核",
                "description": "短剧成片抽帧质检：小窗/语种/穿帮/中国元素/字幕版式/违规素材，导出 Excel",
                "category": "tools",
                "status": "ready",
                "icon": "file",
                "route_path": "/tools/video-review",
                "allowed": True,
            }
        ],
        routers=[
            RouterMount(router, prefix="/api/tools/video-review", tags=["工具-视频审核"]),
        ],
        agent_tools=[
            {
                "name": "video_review.meta",
                "description": "查看视频审核工具配置、ffmpeg 状态与近期任务",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/video-review/meta"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "video_review.list_jobs",
                "description": "列出近期视频审核任务",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/video-review/jobs"},
                "args_schema": {
                    "type": "object",
                    "properties": {"limit": {"type": "integer"}},
                },
            },
            {
                "name": "video_review.get_job",
                "description": "读取某个视频审核任务状态、日志与报告路径",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/video-review/jobs/{job_id}"},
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
