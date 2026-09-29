from __future__ import annotations

import os
import shutil
import sys
import inspect
import yaml
from functools import wraps
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool

from backend.paths import PROJECT_ROOT
from backend.bootstrap import bootstrap_environment
from drama_runtime_config import (
    DramaRuntimePaths,
    export_drama_runtime_paths,
    log_drama_path_table,
    log_unexpected_databases,
    resolve_drama_runtime_paths,
    write_api_runtime_contract,
)
from drama_runtime.slicer.atomic_io import atomic_write_text

RUNTIME_ROOT = PROJECT_ROOT / "drama_runtime"


def _merge_missing_defaults(current: dict, defaults: dict) -> bool:
    changed = False
    for key, default in defaults.items():
        if key not in current:
            current[key] = default
            changed = True
        elif isinstance(current[key], dict) and isinstance(default, dict):
            changed = _merge_missing_defaults(current[key], default) or changed
    return changed


def merge_runtime_config_defaults(template_path: Path, runtime_path: Path) -> bool:
    """Add new template defaults without replacing any operator setting."""
    if not template_path.exists():
        return False
    if not runtime_path.exists():
        runtime_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(runtime_path, template_path.read_text(encoding="utf-8"))
        return True
    defaults = yaml.safe_load(template_path.read_text(encoding="utf-8")) or {}
    current = yaml.safe_load(runtime_path.read_text(encoding="utf-8")) or {}
    if not isinstance(defaults, dict) or not isinstance(current, dict):
        return False
    changed = _merge_missing_defaults(current, defaults)
    try:
        default_version = int(defaults.get("config_schema_version") or 0)
    except (TypeError, ValueError):
        default_version = 0
    try:
        current_version = int(current.get("config_schema_version") or 0)
    except (TypeError, ValueError):
        current_version = 0
    if default_version > current_version:
        current["config_schema_version"] = default_version
        changed = True
    if changed:
        atomic_write_text(
            runtime_path,
            yaml.safe_dump(current, allow_unicode=True, sort_keys=False),
        )
    return changed


@lru_cache(maxsize=1)
def runtime_paths() -> DramaRuntimePaths:
    bootstrap_environment()
    return resolve_drama_runtime_paths(project_root=PROJECT_ROOT)


def prepare_runtime(paths: DramaRuntimePaths | None = None) -> DramaRuntimePaths:
    paths = paths or runtime_paths()
    runtime = str(RUNTIME_ROOT)
    if runtime not in sys.path:
        sys.path.insert(0, runtime)
    export_drama_runtime_paths(paths)
    paths.data_root.mkdir(parents=True, exist_ok=True)
    if not paths.config_root.exists():
        paths.config_root.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(RUNTIME_ROOT / "config", paths.config_root)
    else:
        merge_runtime_config_defaults(
            RUNTIME_ROOT / "config" / "settings.yaml",
            paths.config_root / "settings.yaml",
        )
    write_api_runtime_contract(paths)
    log_drama_path_table(paths, role="API")
    log_unexpected_databases(paths)
    from web.backend.rule_repository import log_rule_repository_diagnostics

    log_rule_repository_diagnostics(paths, role="API")
    return paths


@lru_cache(maxsize=1)
def legacy_app() -> FastAPI:
    paths = prepare_runtime()
    from web.backend.app import create_app

    return create_app(runtime_paths=paths)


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
        # FastAPI normally sends synchronous route functions to its thread
        # pool. Cloning them behind an async wrapper used to execute slow
        # Feishu/shared-drive checks directly on the event loop, blocking even
        # /api/health until the watchdog killed the server.
        if inspect.iscoroutinefunction(endpoint):
            value = await endpoint(*args, **kwargs)
        else:
            value = await run_in_threadpool(endpoint, *args, **kwargs)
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
