"""Cheap liveness and structured dependency readiness for EVA services."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import threading
import time
from typing import Any

from backend.paths import PROJECT_ROOT
from drama_runtime_config import DramaRuntimePaths, resolve_drama_runtime_paths


_state_lock = threading.Lock()
_initialization: dict[str, Any] = {"status": "pending", "steps": {}}


def reset_initialization_state() -> None:
    global _initialization
    with _state_lock:
        _initialization = {"status": "pending", "steps": {}}


def mark_initialization_started(step_names: list[str]) -> None:
    global _initialization
    with _state_lock:
        _initialization = {
            "status": "running",
            "started_at": time.time(),
            "steps": {name: {"status": "pending"} for name in step_names},
        }


def mark_initialization_step(name: str, *, status: str, error: str | None = None) -> None:
    with _state_lock:
        step = {"status": status, "finished_at": time.time()}
        if error:
            step["error"] = error[:500]
        _initialization.setdefault("steps", {})[name] = step


def mark_initialization_finished() -> None:
    with _state_lock:
        steps = _initialization.get("steps", {})
        _initialization["status"] = (
            "ready" if steps and all(value.get("status") == "ok" for value in steps.values()) else "degraded"
        )
        _initialization["finished_at"] = time.time()


def initialization_component() -> dict[str, Any]:
    with _state_lock:
        public = json.loads(json.dumps(_initialization))
    for step in public.get("steps", {}).values():
        error = step.pop("error", None)
        if error:
            step["error_type"] = str(error).split(":", 1)[0]
    return public


def mysql_component() -> dict[str, Any]:
    started = time.monotonic()
    try:
        from backend.db import db_conn

        with db_conn(connect_timeout_seconds=1, read_timeout_seconds=1, write_timeout_seconds=1) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                row = cur.fetchone() or {}
        if int(row.get("ok") or 0) != 1:
            raise RuntimeError("unexpected MySQL ping response")
        return {
            "status": "ok",
            "latency_ms": round((time.monotonic() - started) * 1000),
        }
    except Exception as exc:  # noqa: BLE001 - readiness must report, never escape.
        return {
            "status": "unavailable",
            "error": "MySQL dependency unavailable",
            "error_type": type(exc).__name__,
            "latency_ms": round((time.monotonic() - started) * 1000),
        }


def _paths() -> DramaRuntimePaths:
    return resolve_drama_runtime_paths(project_root=PROJECT_ROOT)


def drama_runtime_component(*, paths: DramaRuntimePaths | None = None) -> dict[str, Any]:
    paths = paths or _paths()
    missing = [
        name
        for name, path in (
            ("data_root", paths.data_root),
            ("input_root", paths.input_root),
            ("output_root", paths.output_root),
            ("config_root", paths.config_root),
            ("rules_root", paths.rules_root),
        )
        if not path.exists()
    ]
    if missing:
        return {"status": "unavailable", "missing": missing}
    return {"status": "ok"}


def drama_db_component(*, paths: DramaRuntimePaths | None = None) -> dict[str, Any]:
    paths = paths or _paths()
    if not paths.job_db.is_file():
        return {"status": "unavailable", "error": "configured Drama Job DB does not exist"}
    try:
        uri = f"file:{paths.job_db}?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=1) as conn:
            rows = conn.execute("SELECT status, COUNT(*) FROM job_items GROUP BY status").fetchall()
        return {"status": "ok", "jobs": {str(k): int(v) for k, v in rows}}
    except Exception as exc:  # noqa: BLE001
        return {"status": "unavailable", "error": f"{type(exc).__name__}: {exc}"[:500]}


def worker_status_path(paths: DramaRuntimePaths | None = None) -> Path:
    selected = paths or _paths()
    explicit = os.getenv("DRAMA_WORKER_STATUS_PATH")
    return Path(explicit).expanduser().resolve() if explicit else selected.job_db.with_suffix(".worker-status.json")


def _process_matches(pid: int, *tokens: str) -> bool:
    if pid <= 1:
        return False
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            check=False,
            capture_output=True,
            text=True,
            timeout=1,
        )
    except Exception:  # noqa: BLE001
        return False
    command = result.stdout.strip()
    if result.returncode != 0:
        return False
    if all(token in command for token in tokens):
        return True
    # macOS resolves venv/bin/python to a Homebrew executable in ps, so
    # a supervisor command may not expose the full project root.
    # Require BOTH the exact worker command and a verified working directory.
    if (str(PROJECT_ROOT) not in command and str(PROJECT_ROOT) in tokens
            and all(token in command for token in tokens if token != str(PROJECT_ROOT))):
        try:
            location = subprocess.run(
                ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
                check=False, capture_output=True, text=True, timeout=1,
            )
        except Exception:
            return False
        if location.returncode != 0:
            return False
        return any(line == "n" + str(PROJECT_ROOT) for line in location.stdout.splitlines())
    return False


def drama_worker_component(
    *,
    paths: DramaRuntimePaths | None = None,
    stale_after: float | None = None,
    verify_processes: bool = True,
) -> dict[str, Any]:
    paths = paths or _paths()
    status_file = worker_status_path(paths)
    database = drama_db_component(paths=paths)
    jobs = database.get("jobs", {}) if database.get("status") == "ok" else {}
    if not status_file.is_file():
        return {"status": "unavailable", "stale": True, "jobs": jobs, "error": "worker heartbeat missing"}
    try:
        payload = json.loads(status_file.read_text(encoding="utf-8"))
        heartbeat_at = float(payload["heartbeat_at"])
        worker_pid = int(payload["worker_pid"])
        supervisor_pid = int(payload["supervisor_pid"])
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        return {"status": "unavailable", "stale": True, "jobs": jobs, "error": f"invalid heartbeat: {exc}"}
    threshold = float(stale_after or os.getenv("DRAMA_WORKER_STALE_AFTER_SECONDS", "30"))
    age = max(0.0, time.time() - heartbeat_at)
    stale = age > threshold
    supervisor_ok = True
    worker_ok = True
    if verify_processes:
        supervisor_ok = _process_matches(supervisor_pid, str(PROJECT_ROOT), "web.backend.worker", "--supervise")
        worker_ok = _process_matches(worker_pid, str(PROJECT_ROOT), "web.backend.worker", "--db")
    status = "ok" if not stale and supervisor_ok and worker_ok and database.get("status") == "ok" else "stale"
    return {
        "status": status,
        "stale": status != "ok",
        "heartbeat_age_seconds": round(age, 3),
        "supervisor_pid": supervisor_pid,
        "worker_pid": worker_pid,
        "supervisor_alive": supervisor_ok,
        "worker_alive": worker_ok,
        "jobs": jobs,
    }


def readiness_snapshot() -> dict[str, Any]:
    components = {
        "backend": {"status": "ok"},
        "mysql": mysql_component(),
        "drama_runtime": drama_runtime_component(),
        "drama_db": drama_db_component(),
        "drama_worker": drama_worker_component(),
        "initialization": initialization_component(),
    }
    required = ("backend", "mysql", "drama_runtime", "drama_db", "drama_worker")
    steps = components["initialization"].get("steps", {})
    auth_schema_ready = steps.get("auth_schema", {}).get("status") == "ok"
    ready = all(components[name].get("status") == "ok" for name in required) and auth_schema_ready
    return {"ready": ready, "components": components}
