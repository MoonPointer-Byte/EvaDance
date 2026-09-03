"""平台功能目录 — 从 plugins/*/manifest.py 汇总，前期不做权限过滤。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from backend.plugins.registry import collect_modules

router = APIRouter()


@router.get("/modules")
def list_modules(category: str | None = Query(None)):
    items = collect_modules()
    if category:
        items = [m for m in items if m["category"] == category]
    return {"items": items, "auth_required": False}
