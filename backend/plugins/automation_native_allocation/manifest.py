"""端原生剧目分配自动化插件声明。"""

from backend.plugins.automation_native_allocation.routes import router
from backend.plugins.registry import PluginManifest, RouterMount


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="automation_native_allocation",
        modules=[
            {
                "code": "native-allocation",
                "name": "端原生剧目分配",
                "description": "连接 Satori 与飞书，按比例池和均分池生成只读分组预览",
                "category": "automation",
                "status": "beta",
                "icon": "shuffle",
                "route_path": "/automation/native-allocation",
                "allowed": True,
            }
        ],
        routers=[
            RouterMount(
                router,
                prefix="/api/automation/native-allocation",
                tags=["端原生剧目分配"],
            )
        ],
    )
