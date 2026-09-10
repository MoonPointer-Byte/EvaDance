from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.tools_drama_workbench.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="tools_drama_workbench",
        modules=[{
            "code": "drama-workbench",
            "name": "短剧管理",
            "description": "项目、剧集物料、剪辑规则与成片的一体化工作台",
            "category": "tools",
            "status": "test",
            "icon": "file",
            "route_path": "/tools/drama-workbench",
            "allowed": True,
        }],
        routers=[RouterMount(router, prefix="/api/tools/drama-workbench", tags=["工具-短剧管理"])],
    )
