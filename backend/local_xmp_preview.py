"""MacBook-only preview of real EVA read-only API, no startup migrations/jobs."""
from contextlib import asynccontextmanager

from fastapi import Request
from fastapi.responses import JSONResponse

from backend.main import app


@asynccontextmanager
async def local_preview_lifespan(_app):
    # Do not run normal EVA background initialization against shared MySQL.
    yield


app.router.lifespan_context = local_preview_lifespan


@app.middleware("http")
async def preview_readonly_guard(request: Request, call_next):
    path = request.url.path
    if (path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS")
            and path not in ("/api/auth/login",)):
        return JSONResponse(
            {"detail": "MacBook 实测环境为只读模式：为保护共享生产数据，手动同步、修改配置和付费审核暂不可执行"},
            status_code=403,
        )
    return await call_next(request)
