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
                "status": "ready",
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
        agent_tools=[
            {
                "name": "native_allocation.meta",
                "description": (
                    "查看端原生剧目分配能力：是否已配置 Satori/飞书、分组快照、比例池/均分池规则。"
                    "与 assignment.*（MINIS 优化师分配）不是同一套。"
                ),
                "risk": "read",
                "http": {"method": "GET", "path": "/api/automation/native-allocation/meta"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "native_allocation.dry_run",
                "description": (
                    "端原生剧目分配只读预览：拉取 Satori 投放数据与飞书待分配记录，"
                    "按消耗阈值分比例池/均分池并建议一组/二组/三组。不会写入飞书。"
                    "缺日期时默认收入周期=上一完整自然周，累计消耗=2026-04-01 至今天。"
                ),
                "risk": "read",
                "http": {"method": "POST", "path": "/api/automation/native-allocation/dry-run"},
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "revenue_start": {
                            "type": "string",
                            "description": "收入周期开始 YYYY-MM-DD",
                        },
                        "revenue_end": {
                            "type": "string",
                            "description": "收入周期结束 YYYY-MM-DD",
                        },
                        "cumulative_start": {
                            "type": "string",
                            "description": "累计消耗开始 YYYY-MM-DD",
                        },
                        "cumulative_end": {
                            "type": "string",
                            "description": "累计消耗结束 YYYY-MM-DD",
                        },
                    },
                },
            },
        ],
    )
