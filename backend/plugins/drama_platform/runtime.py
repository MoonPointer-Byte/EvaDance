from __future__ import annotations

import os
import shutil
import sys
import inspect
from functools import wraps
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute

from backend.paths import PROJECT_ROOT

RUNTIME_ROOT = PROJECT_ROOT / "drama_runtime"


def prepare_runtime() -> None:
    runtime = str(RUNTIME_ROOT)
    if runtime not in sys.path:
        sys.path.insert(0, runtime)
    data_root = Path(os.environ.setdefault("DRAMA_DATA_ROOT", str(PROJECT_ROOT / "data" / "drama"))).expanduser()
    config_root = Path(os.environ.setdefault("DRAMA_CONFIG_ROOT", str(data_root / "config"))).expanduser()
    if not config_root.exists():
        config_root.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(RUNTIME_ROOT / "config", config_root)
    os.environ.setdefault("DRAMA_DISABLE_LEGACY_BOOTSTRAP", "1")


@lru_cache(maxsize=1)
def legacy_app() -> FastAPI:
    prepare_runtime()
    from web.backend.app import create_app

    return create_app()


def api_router() -> APIRouter:
    """Clone stable endpoints under /api/drama without legacy middleware/cookies."""
    router = APIRouter()
    for route in legacy_app().routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api/"):
            continue
        if route.path in {"/api/auth/login", "/api/auth/logout"}:
            continue
        router.add_api_route(
            route.path.removeprefix("/api"),
            _namespaced_endpoint(route.endpoint),
            methods=route.methods,
            response_model=route.response_model,
            status_code=route.status_code,
            tags=route.tags,
            dependencies=route.dependencies,
            summary=route.summary,
            description=route.description,
            responses=route.responses,
            deprecated=route.deprecated,
            name=route.name,
            operation_id=route.operation_id,
            response_class=route.response_class,
        )
    return router


def _namespaced_endpoint(endpoint):
    @wraps(endpoint)
    async def wrapped(*args, **kwargs):
        value = endpoint(*args, **kwargs)
        if inspect.isawaitable(value):
            value = await value
        return _namespace_urls(value)

    return wrapped


def _namespace_urls(value):
    if isinstance(value, dict):
        return {key: _namespace_urls(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_namespace_urls(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_namespace_urls(item) for item in value)
    if isinstance(value, str) and value.startswith("/api/"):
        return f"/api/drama{value[4:]}"
    return value
