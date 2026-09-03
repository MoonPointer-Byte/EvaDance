"""Agent 对话 / Run 持久化：data/agent_runs/。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.paths import PROJECT_ROOT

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
    """写入 run 快照 + 事件流水。"""
    try:
        ensure_store_dir()
        run_id = str(run.get("id") or "unknown")
        path = run_path(run_id)
        saved_at = datetime.now(timezone.utc).isoformat()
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
    ensure_store_dir()
    out: dict[str, dict[str, Any]] = {}
    for path in STORE_DIR.glob("*.json"):
        if path.name.endswith(".events.json"):
            continue
        run = load_run_file(path)
        if run:
            out[str(run["id"])] = run
    return out


def delete_run_files(run_id: str) -> bool:
    ok = False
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
    """把磁盘 run 合并进内存表（不覆盖已有更新的内存项）。"""
    global _LOADED
    disk = load_all_runs()
    added = 0
    for rid, run in disk.items():
        if rid not in target:
            target[rid] = run
            added += 1
        else:
            # 磁盘更新时间更新则覆盖（进程重启后内存空，通常走 not in）
            mem_u = str(target[rid].get("updated_at") or "")
            disk_u = str(run.get("updated_at") or "")
            if disk_u > mem_u:
                target[rid] = run
    _LOADED = True
    return added


def is_hydrated() -> bool:
    return _LOADED
