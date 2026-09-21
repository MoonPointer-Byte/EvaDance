from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from backend.auth import service as auth_service
from backend.plugins.drama_platform.runtime import RUNTIME_ROOT

router = APIRouter()
STATIC_ROOT = (RUNTIME_ROOT / "web" / "static").resolve()


def _user(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        user = auth_service.user_from_token(request.cookies.get(auth_service.SESSION_COOKIE))
    if not user:
        raise HTTPException(status_code=401, detail="请先登录 EVA Dance")
    return user


def _require(request: Request, capability: str) -> dict:
    user = _user(request)
    if capability not in set(user.get("permissions") or []):
        raise HTTPException(status_code=403, detail="当前账号没有短剧管理权限")
    return user


@router.get("/ui/app", include_in_schema=False)
def drama_page(request: Request):
    _require(request, "drama.access")
    return FileResponse(STATIC_ROOT / "index.html", media_type="text/html", headers={"Cache-Control": "no-store"})


@router.get("/ui/rules-admin", include_in_schema=False)
def drama_rules_page(request: Request):
    _require(request, "drama.rule.manage")
    return FileResponse(STATIC_ROOT / "rules-admin.html", media_type="text/html", headers={"Cache-Control": "no-store"})


@router.get("/ui/static/{asset_path:path}", include_in_schema=False)
def drama_static(asset_path: str):
    path = (STATIC_ROOT / asset_path).resolve()
    if STATIC_ROOT not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="资源不存在")
    return FileResponse(path, headers={"Cache-Control": "no-store"})
