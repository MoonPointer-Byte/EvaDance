"""CSV 预览器插件声明。"""

from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.tools_csv_viewer.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="tools_csv_viewer",
        modules=[
            {
                "code": "csv-viewer",
                "name": "CSV 预览器",
                "description": "在线预览 CSV / TSV，支持上传与 data 目录文件",
                "category": "tools",
                "status": "ready",
                "icon": "file",
                "route_path": "/tools/csv-viewer",
                "allowed": True,
            }
        ],
        routers=[
            RouterMount(router, prefix="/api/tools/csv-viewer", tags=["工具-CSV预览"]),
        ],
        agent_tools=[
            {
                "name": "csv_viewer.meta",
                "description": "查看 CSV 预览器配置与 data 目录近期 CSV 列表",
                "risk": "read",
                "http": {"method": "GET", "path": "/api/tools/csv-viewer/meta"},
                "args_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "csv_viewer.preview_path",
                "description": "预览 data/ 下某个 CSV 文件的表头与前若干行",
                "risk": "read",
                "http": {"method": "POST", "path": "/api/tools/csv-viewer/preview-path"},
                "args_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "相对 data/ 的路径"},
                        "max_rows": {"type": "integer"},
                        "encoding": {"type": "string"},
                    },
                    "required": ["path"],
                },
            },
        ],
    )
