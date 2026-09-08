from __future__ import annotations

import os

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from backend.auth import service

PUBLIC_PATHS = {
    "/api/health", "/api/auth/login", "/api/auth/register",
    "/docs", "/openapi.json", "/redoc",
}


class AuthenticationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path
        if request.method == "OPTIONS" or not path.startswith("/api/") or path in PUBLIC_PATHS:
            return await call_next(request)

        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            allowed = {
                "http://localhost:5173", "http://127.0.0.1:5173",
                "http://localhost:5174", "http://127.0.0.1:5174",
            }
            configured = os.getenv("EVA_ALLOWED_ORIGINS", "")
            allowed.update(item.strip() for item in configured.split(",") if item.strip())
            if origin and origin not in allowed:
                return JSONResponse({"detail": "请求来源不受信任"}, status_code=403)

        user = service.user_from_token(request.cookies.get(service.SESSION_COOKIE))
        if not user:
            return JSONResponse({"detail": "请先登录"}, status_code=401)
        request.state.user = user

        permission = service.required_permission(path)
        if permission and not user["is_admin"] and permission not in user["permissions"]:
            return JSONResponse({"detail": "当前账号没有此功能权限"}, status_code=403)
        return await call_next(request)
