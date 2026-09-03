"""EvaDance 平台后端入口 — FastAPI。

平台壳：catalog / resources / files
业务功能：backend/plugins/*/manifest.py 自行注册，减少多人改 main 的冲突。
数据接入：backend/integrations/{satori,feishu}_scraper
"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.plugins.registry import mount_plugin_routers  # noqa: E402
from backend.routes import catalog, files, resources  # noqa: E402

app = FastAPI(title="EvaDance 工具平台 API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 平台公共能力（大家尽量少改）
app.include_router(catalog.router, prefix="/api/catalog", tags=["目录"])
app.include_router(resources.router, prefix="/api/resources", tags=["资源"])
app.include_router(files.router, prefix="/api/files", tags=["文件"])

# 各业务插件自注册
mount_plugin_routers(app)


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "EvaDance"}
