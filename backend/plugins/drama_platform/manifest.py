from backend.plugins.drama_platform.pages import router as pages_router
from backend.plugins.drama_platform.runtime import api_router
from backend.plugins.registry import PluginManifest, RouterMount


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="drama_platform",
        modules=[{
            "code": "drama",
            "name": "短剧管理",
            "description": "项目、字幕、剪辑规则、审核、渲染与任务队列",
            "category": "drama",
            "status": "ready",
            "icon": "file",
            "route_path": "/drama",
            "allowed": True,
        }],
        routers=[
            RouterMount(api_router(), prefix="/api/drama", tags=["短剧管理"]),
            RouterMount(pages_router, prefix="/api/drama", tags=[]),
        ],
    )
