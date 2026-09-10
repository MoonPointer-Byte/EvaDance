from __future__ import annotations

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from backend.auth import service
from backend.auth.origins import is_allowed_origin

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
            if not is_allowed_origin(origin):
                return JSONResponse({"detail": "请求来源不受信任"}, status_code=403)

        user = service.user_from_token(request.cookies.get(service.SESSION_COOKIE))
        if not user:
            return JSONResponse({"detail": "请先登录"}, status_code=401)
        request.state.user = user

        permission = service.required_permission(path)
        if permission and not user["is_admin"] and permission not in user["permissions"]:
            return JSONResponse({"detail": "当前账号没有此功能权限"}, status_code=403)
        return await call_next(request)
