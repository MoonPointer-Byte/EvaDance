"""插件注册表：各功能包只改自己的 manifest，避免多人改同一文件冲突。"""

from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field
from typing import Any, Callable

from fastapi import APIRouter, FastAPI


@dataclass
class RouterMount:
    router: APIRouter
    prefix: str
    tags: list[str] = field(default_factory=list)


@dataclass
class PluginManifest:
    """单个功能插件的声明。"""

    id: str
    modules: list[dict[str, Any]] = field(default_factory=list)
    routers: list[RouterMount] = field(default_factory=list)
    # Step 5：插件可声明 Agent 可调用工具（name / description / risk / http / args_schema）
    agent_tools: list[dict[str, Any]] = field(default_factory=list)


def collect_agent_tools() -> list[dict[str, Any]]:
    """聚合各插件 agent_tools（去重按 name）。"""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for manifest in load_manifests():
        for raw in manifest.agent_tools or []:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            items.append({**raw, "plugin": manifest.id})
    return items


def _iter_manifest_modules():
    import backend.plugins as plugins_pkg

    for mod in pkgutil.iter_modules(plugins_pkg.__path__, plugins_pkg.__name__ + "."):
        if mod.name.endswith(".registry") or mod.name.endswith(".__init__"):
            continue
        # only packages with manifest submodule, or modules named manifest_*
        name = mod.name
        if mod.ispkg:
            try:
                yield importlib.import_module(f"{name}.manifest")
            except ModuleNotFoundError:
                continue
        elif name.rsplit(".", 1)[-1].startswith("manifest"):
            yield importlib.import_module(name)


_manifests_cache: list[PluginManifest] | None = None
_modules_cache: list[dict[str, Any]] | None = None


def clear_registry_cache() -> None:
    """测试或热重载后可主动清空。"""
    global _manifests_cache, _modules_cache
    _manifests_cache = None
    _modules_cache = None


def load_manifests(*, use_cache: bool = True) -> list[PluginManifest]:
    global _manifests_cache
    if use_cache and _manifests_cache is not None:
        return _manifests_cache
    manifests: list[PluginManifest] = []
    for mod in _iter_manifest_modules():
        builder: Callable[[], PluginManifest] | None = getattr(mod, "build_manifest", None)
        if builder is None:
            continue
        manifests.append(builder())
    manifests.sort(key=lambda m: m.id)
    if use_cache:
        _manifests_cache = manifests
    return manifests


def collect_modules(*, use_cache: bool = True) -> list[dict[str, Any]]:
    """汇总功能目录；默认进程内缓存，避免每次扫盘/重载 manifest（外接盘 + ASR 时尤其慢）。"""
    global _modules_cache
    if use_cache and _modules_cache is not None:
        return list(_modules_cache)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for manifest in load_manifests(use_cache=use_cache):
        for module in manifest.modules:
            code = module.get("code")
            if not code or code in seen:
                continue
            seen.add(code)
            items.append(module)
    if use_cache:
        _modules_cache = list(items)
    return items


def mount_plugin_routers(app: FastAPI) -> None:
    # 启动挂载扫一遍，并写入缓存，避免首屏目录再扫盘
    global _manifests_cache
    manifests = load_manifests(use_cache=False)
    _manifests_cache = manifests
    for manifest in manifests:
        for mount in manifest.routers:
            # Plugin initialization is centrally run in a background thread by
            # backend.startup. Synchronous router startup hooks would otherwise
            # block Uvicorn readiness on repeated MySQL connection attempts.
            mount.router.on_startup.clear()
            app.include_router(mount.router, prefix=mount.prefix, tags=mount.tags)
    collect_modules(use_cache=True)
