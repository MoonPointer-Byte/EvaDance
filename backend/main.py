"""EvaDance 平台后端入口 — FastAPI。

平台壳：catalog / resources / files
业务功能：backend/plugins/*/manifest.py 自行注册，减少多人改 main 的冲突。
数据接入：backend/integrations/{satori,feishu}_scraper
"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
import threading

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Configuration loading is an explicit bootstrap boundary.  It must precede
# registry discovery because manifests may construct embedded applications.
from backend.bootstrap import bootstrap_environment  # noqa: E402

bootstrap_environment()

from backend.plugins.registry import mount_plugin_routers  # noqa: E402
from backend.routes import catalog, files, resources  # noqa: E402
from backend.auth.middleware import AuthenticationMiddleware  # noqa: E402
from backend.auth import routes as auth_routes  # noqa: E402
from backend.auth.origins import CORS_ORIGIN_REGEX, configured_origins  # noqa: E402
from backend.runtime_health import readiness_snapshot  # noqa: E402
from backend.startup import run_startup_initialization  # noqa: E402

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    initializer = threading.Thread(
        target=run_startup_initialization,
        name="eva-startup-initialization",
        daemon=True,
    )
    initializer.start()
    logger.info("service=backend event=lifespan_started pid=%s initialization=background", os.getpid())
    try:
        yield
    finally:
        from backend.plugins.tools_video_edit import service as video_edit
        from backend.plugins.tools_video_review import service as video_review

        video_edit.shutdown_runners(reason="backend_shutdown")
        from backend.plugins.tools_video_review import batch_queue
        batch_queue.shutdown()
        video_review.shutdown_runners(reason="backend_shutdown")
        logger.info("service=backend event=runner_shutdown_complete pid=%s", os.getpid())


app = FastAPI(title="EvaDance 工具平台 API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(configured_origins()),
    allow_origin_regex=CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(AuthenticationMiddleware)

app.include_router(auth_routes.router, prefix="/api/auth", tags=["账号与权限"])
app.include_router(catalog.router, prefix="/api/catalog", tags=["目录"])
app.include_router(resources.router, prefix="/api/resources", tags=["资源"])
app.include_router(files.router, prefix="/api/files", tags=["文件"])

mount_plugin_routers(app)


@app.get("/api/health")
def health():
    return {"alive": True, "service": "EvaDance"}


@app.get("/api/health/live")
def health_live():
    return {"alive": True, "service": "EvaDance"}


@app.get("/api/health/ready")
def health_ready():
    payload = readiness_snapshot()
    return JSONResponse(payload, status_code=200 if payload["ready"] else 503)
