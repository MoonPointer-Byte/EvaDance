"""Agent Run 持久化：状态进 MySQL；事件流水仍落 data/agent_runs/*.events.jsonl 留痕。"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.paths import PROJECT_ROOT

logger = logging.getLogger(__name__)

STORE_DIR = PROJECT_ROOT / "data" / "agent_runs"
_LOADED = False


def _public_snapshot(run: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in run.items() if not str(k).startswith("_")}


def ensure_store_dir() -> Path:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    return STORE_DIR


def run_path(run_id: str) -> Path:
    return STORE_DIR / f"{run_id}.json"


def persist_run(run: dict[str, Any], event: str = "update") -> str | None:
    """MySQL 存 run 状态 + 聊天消息；本地追加 events.jsonl 留痕。"""
    run_id = str(run.get("id") or "unknown")
    try:
        from backend.plugins.agent_orchestrator.lg_runner import _MSG_STORE
        from backend.services.platform_store import save_agent_run

        save_agent_run(run, messages=list(_MSG_STORE.get(run_id) or []))
    except Exception:  # noqa: BLE001
        logger.exception("save agent run to MySQL failed")
        try:
            from backend.services.platform_store import save_agent_run

            save_agent_run(run)
        except Exception:  # noqa: BLE001
            pass

    try:
        ensure_store_dir()
        run_id = str(run.get("id") or "unknown")
        saved_at = datetime.now(timezone.utc).isoformat()
        # 可选：轻量快照仍写一份，方便离线排查；主权威为 MySQL
        path = run_path(run_id)
        payload = {
            "event": event,
            "saved_at": saved_at,
            "run": _public_snapshot(run),
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        log_path = STORE_DIR / f"{run_id}.events.jsonl"
        with log_path.open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "event": event,
                        "at": saved_at,
                        "status": run.get("status"),
                        "message": (run.get("message") or "")[:120],
                        "step_statuses": [
                            {
                                "id": s.get("id"),
                                "tool": s.get("tool"),
                                "status": s.get("status"),
                            }
                            for s in (run.get("plan") or {}).get("steps") or []
                        ],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        run["audit_path"] = str(path)
        return str(path)
    except Exception:  # noqa: BLE001
        return None


def load_run_file(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        run = data.get("run") if isinstance(data, dict) else None
        if not isinstance(run, dict) or not run.get("id"):
            return None
        run.setdefault("audit_path", str(path))
        return run
    except Exception:  # noqa: BLE001
        return None


def load_all_runs() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    messages_by_id: dict[str, Any] = {}
    try:
        from backend.plugins.agent_orchestrator.message_codec import loads_messages
        from backend.services.platform_store import list_agent_runs

        for run in list_agent_runs(limit=200):
            rid = str(run.get("id") or "")
            if not rid:
                continue
            raw_msgs = run.pop("_messages", None)
            out[rid] = run
            if raw_msgs is not None:
                messages_by_id[rid] = loads_messages(raw_msgs)
    except Exception:  # noqa: BLE001
        logger.exception("list agent runs from MySQL failed")

    # 兼容：MySQL 空时从旧磁盘快照灌入
    if not out:
        ensure_store_dir()
        for path in STORE_DIR.glob("*.json"):
            if ".events." in path.name:
                continue
            run = load_run_file(path)
            if run:
                out[str(run["id"])] = run
                try:
                    from backend.services.platform_store import save_agent_run

                    save_agent_run(run)
                except Exception:  # noqa: BLE001
                    pass

    # 恢复 LLM 会话消息到内存
    if messages_by_id:
        try:
            from backend.plugins.agent_orchestrator.lg_runner import _MSG_STORE

            for rid, msgs in messages_by_id.items():
                if msgs and rid not in _MSG_STORE:
                    _MSG_STORE[rid] = msgs
        except Exception:  # noqa: BLE001
            logger.exception("restore agent message store failed")
    return out


def delete_run_files(run_id: str) -> bool:
    ok = False
    try:
        from backend.db import execute

        execute("DELETE FROM ag_runs WHERE id = %s", (run_id,))
        ok = True
    except Exception:  # noqa: BLE001
        pass
    path = run_path(run_id)
    if path.exists():
        path.unlink()
        ok = True
    events = STORE_DIR / f"{run_id}.events.jsonl"
    if events.exists():
        events.unlink()
        ok = True
    return ok


def hydrate_runs(target: dict[str, dict[str, Any]]) -> int:
    """把 MySQL（或磁盘兼容）run 合并进内存表。"""
    global _LOADED
    disk = load_all_runs()
    added = 0
    for rid, run in disk.items():
        if rid not in target:
            target[rid] = run
            added += 1
        else:
            mem_u = str(target[rid].get("updated_at") or "")
            disk_u = str(run.get("updated_at") or "")
            if disk_u > mem_u:
                target[rid] = run
    _LOADED = True
    return added


def is_hydrated() -> bool:
    return _LOADED
