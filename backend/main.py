"""FastAPI 后端入口 — 优化师分配"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.routes import assignment, files, optimizer_mapping  # noqa: E402

app = FastAPI(title="优化师分配 API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(assignment.router, prefix="/api/assignment", tags=["优化师分配"])
app.include_router(
    optimizer_mapping.router,
    prefix="/api/assignment/optimizer-mappings",
    tags=["优化师映射"],
)
app.include_router(files.router, prefix="/api/files", tags=["文件"])


@app.get("/api/health")
def health():
    return {"status": "ok"}
