"""Agent run 审计落盘（兼容旧 import，实现委托 store）。"""

from __future__ import annotations

from typing import Any

from backend.plugins.agent_orchestrator.store import persist_run as _persist

AUDIT_DIR = None  # 兼容；实际路径见 store.STORE_DIR


def persist_run(run: dict[str, Any], event: str = "update") -> str | None:
    return _persist(run, event=event)
