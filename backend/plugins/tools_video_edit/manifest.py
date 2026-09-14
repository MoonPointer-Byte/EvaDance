"""内嵌式视频剪辑插件声明。"""

from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.tools_video_edit.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="tools_video_edit",
        modules=[
            {
                "code": "video-edit",
                "name": "视频剪辑",
                "description": "内嵌式快剪：裁剪拼接、片段过渡、字幕、BGM/内置配乐，用户与 Agent 共用工程 JSON",
                "category": "tools",
                "status": "ready",
                "icon": "file",
                "route_path": "/tools/video-edit",
                "allowed": True,
            }
        ],
        routers=[
            RouterMount(router, prefix="/api/tools/video-edit", tags=["工具-视频剪辑"]),
        ],
        agent_tools=[
            {
                "name": "video_edit.meta",
                "description": "查看视频剪辑工具状态、近期工程与渲染任务、ffmpeg 是否可用",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/video-edit/meta"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "video_edit.create_project",
                "description": "创建剪辑工程；请按素材比例传 width/height（横屏如 1920x1080，竖屏如 1080x1920），勿默认一律竖屏",
                "risk": "write",
                "http": {"method": "POST", "path": "/api/tools/video-edit/projects"},
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "width": {"type": "integer"},
                        "height": {"type": "integer"},
                        "fps": {"type": "integer"},
                    },
                },
            },
            {
                "name": "video_edit.get_project",
                "description": "读取剪辑工程（时间线、字幕、BGM、素材列表）",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/video-edit/projects/{project_id}"},
                "args_schema": {
                    "type": "object",
                    "required": ["project_id"],
                    "properties": {"project_id": {"type": "string"}},
                },
            },
            {
                "name": "video_edit.set_timeline",
                "description": (
                    "整轨设置时间线：video_track/audio_track/text_track（推荐 Agent 一次提交）。"
                    "video_track 片段可选开头 transition+transition_dur（进入本段；首段 fadeblack/fadewhite），"
                    "以及结尾 outro+outro_dur（接到下一段优先用上一段 outro；末段淡出到黑/白）。"
                    "过渡类型含 fade/wipeleft/slideleft/circleopen 等，时长建议 0.3~1.0 秒。"
                    "保留原声时 audio_track=[]；加 BGM 时用独立音频 asset_id（可用内置 stock_*），"
                    "volume 建议 0.15~0.35，loop 默认 true 可循环铺满。"
                    "勿把同一视频 asset 再写入 audio_track。"
                ),
                "risk": "write",
                "http": {"method": "PUT", "path": "/api/tools/video-edit/projects/{project_id}/timeline"},
                "args_schema": {
                    "type": "object",
                    "required": ["project_id"],
                    "properties": {
                        "project_id": {"type": "string"},
                        "video_track": {"type": "array"},
                        "audio_track": {"type": "array"},
                        "text_track": {"type": "array"},
                        "fps": {"type": "integer"},
                        "width": {"type": "integer"},
                        "height": {"type": "integer"},
                    },
                },
            },
            {
                "name": "video_edit.list_stock_bgm",
                "description": "列出内置配乐（stock_* asset_id），可直接写入 audio_track 作为 BGM",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/video-edit/stock-bgm"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "video_edit.render",
                "description": "按当前工程 JSON 异步渲染导出成片",
                "risk": "write",
                "http": {"method": "POST", "path": "/api/tools/video-edit/render"},
                "args_schema": {
                    "type": "object",
                    "required": ["project_id"],
                    "properties": {"project_id": {"type": "string"}},
                },
            },
            {
                "name": "video_edit.get_job",
                "description": "查询渲染任务状态与日志",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/video-edit/jobs/{job_id}"},
                "args_schema": {
                    "type": "object",
                    "required": ["job_id"],
                    "properties": {"job_id": {"type": "string"}},
                },
            },
            {
                "name": "video_edit.list_jobs",
                "description": "列出近期渲染任务",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/video-edit/jobs"},
                "args_schema": {
                    "type": "object",
                    "properties": {"limit": {"type": "integer"}},
                },
            },
        ],
    )
