"""EvaDance 平台后端入口 — FastAPI。

优化师分配相关逻辑已迁入 EvaDance/backend/assignment_agent 与 routes。
工具爬虫仍复用项目根目录 satori_scraper / feishu_scraper。
前期不做身份鉴权，全功能开放。
"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from EvaDance.backend.routes import (  # noqa: E402
    assignment,
    catalog,
    files,
    optimizer_mapping,
    resources,
    tools,
)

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

app.include_router(catalog.router, prefix="/api/catalog", tags=["平台目录"])
app.include_router(tools.router, prefix="/api/tools", tags=["工具"])
app.include_router(resources.router, prefix="/api/resources", tags=["资源留痕"])
app.include_router(assignment.router, prefix="/api/assignment", tags=["自动化-分配"])
app.include_router(
    optimizer_mapping.router,
    prefix="/api/assignment/optimizer-mappings",
    tags=["自动化-优化师映射"],
)
app.include_router(files.router, prefix="/api/files", tags=["文件"])


@app.get("/api/health")
def health():
    return {"status": "ok", "platform": "EvaDance", "auth": "disabled"}
