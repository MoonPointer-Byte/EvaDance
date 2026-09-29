"""平台功能目录 — 从 plugins/*/manifest.py 汇总，前期不做权限过滤。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from backend.plugins.registry import collect_modules

router = APIRouter()


@router.get("/modules")
def list_modules(request: Request, category: str | None = Query(None)):
    items = collect_modules()
    if category:
        items = [m for m in items if m["category"] == category]
    user = request.state.user
    allowed = set(user["permissions"])
    return {"items": [{**m, "permission_code": _permission_for_module(m), "allowed": _permission_for_module(m) in allowed} for m in items], "auth_required": True}


def _permission_for_module(module: dict) -> str:
    category = str(module.get("category") or "")
    code = str(module.get("code") or "")
    if category == "agent":
        return "agent.platform-agent"
    if category == "drama":
        return "drama.access"
    return f"{category}.{code}"
