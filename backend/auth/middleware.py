from __future__ import annotations

import os
import logging

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.concurrency import run_in_threadpool

from backend.auth import service
from backend.auth.origins import is_allowed_origin

PUBLIC_PATHS = {
    "/api/health", "/api/health/live", "/api/health/ready", "/api/auth/login", "/api/auth/register",
    "/api/auth/password-reset/request", "/api/auth/password-reset/confirm",
    "/docs", "/openapi.json", "/redoc",
}

# 视频审核悬浮插件免登录（内网场景）。VIDEO_REVIEW_OPEN_ACCESS=1 时生效。
_VIDEO_REVIEW_PREFIX = "/api/tools/video-review"
log = logging.getLogger(__name__)


def _video_review_open_access() -> bool:
    raw = (os.environ.get("VIDEO_REVIEW_OPEN_ACCESS") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _plugin_guest_user() -> dict:
    """免登录调用视频审核时的虚拟身份（仅具备本模块权限）。"""
    return {
        "id": None,
        "username": "video-review-plugin",
        "display_name": "视频审核插件",
        "email": "",
        "status": 1,
        "is_admin": False,
        "access_level": 2,
        "roles": [],
        "permissions": ["tools.video-review"],
        "avatar_text": "审",
    }


class AuthenticationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path
        if request.method == "OPTIONS" or not path.startswith("/api/") or path in PUBLIC_PATHS:
            return await call_next(request)

        open_vr = path.startswith(_VIDEO_REVIEW_PREFIX) and _video_review_open_access()

        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            # 免登录审核：扩展 Origin 已在 is_allowed_origin 放行；此处仍校验
            if not is_allowed_origin(origin):
                return JSONResponse({"detail": "请求来源不受信任"}, status_code=403)

        # Session lookup uses MySQL. Keep an occasional LAN/database delay off
        # the ASGI event loop so health checks and unrelated requests remain
        # responsive while the UI is polling task progress.
        try:
            user = await run_in_threadpool(
                service.user_from_token,
                request.cookies.get(service.SESSION_COOKIE),
            )
        except Exception as exc:  # noqa: BLE001 - dependency outage is a 503, not an auth denial.
            log.warning("service=backend event=auth_dependency_unavailable path=%s error=%s", path, exc)
            return JSONResponse(
                {"detail": "认证服务暂不可用", "dependency": "mysql"},
                status_code=503,
            )
        if not user:
            if open_vr:
                request.state.user = _plugin_guest_user()
                return await call_next(request)
            return JSONResponse({"detail": "请先登录"}, status_code=401)
        if user.get("auth_source") == "local_dev" and not service.local_dev_request_allowed(
            request.client.host if request.client else None,
            request.headers.get("origin"),
        ):
            return JSONResponse({"detail": "本地开发账号仅限本机访问"}, status_code=401)
        request.state.user = user
        if user.get("password_change_required") and path not in {
            "/api/auth/me", "/api/auth/me/password", "/api/auth/logout",
        }:
            return JSONResponse(
                {"detail": "管理员已重置密码，请先在个人中心修改临时密码", "password_change_required": True},
                status_code=403,
            )

        permission = service.required_permission(path)
        if permission and permission not in user["permissions"]:
            # 已登录但无权限：开放审核开关时仍允许视频审核路径
            if open_vr:
                return await call_next(request)
            return JSONResponse({"detail": "当前账号没有此功能权限"}, status_code=403)
        return await call_next(request)
