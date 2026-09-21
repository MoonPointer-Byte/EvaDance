"""Compatibility projections for existing workbench endpoints."""
from __future__ import annotations
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from web.backend.job_store import ACTIVE
from web.backend import services


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value else None


def submit_project(store, project_id, stage, options, *, outputs_root, created_by=None, retry=False):
    if not (outputs_root / project_id / "state.json").is_file():
        raise HTTPException(404, "Project not found")
    path = outputs_root / project_id / "task.lock"
    if path.exists():
        lock = services._read_lock(path)
        # A managed task may be queued behind another; legacy unknown locks stay blocked.
        managed = any(i["id"] == lock.get("task_id") for j in store.list(project_id, limit=-1) for i in j["items"])
        if not managed:
            pid = lock.get("pid")
            alive = True
            if isinstance(pid, int) and pid > 0:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    alive = False
            elif retry and services._project_failed(outputs_root / project_id):
                alive = False
            if alive:
                raise HTTPException(409, f"Project task already running: {lock.get('stage', 'unknown')}")
            path.rename(path.with_name(f"task.lock.legacy-{uuid.uuid4().hex}"))
    job = store.submit(stage, [{"project_id": project_id, "stage": stage, "options": options}], created_by=created_by)
    return {"accepted": True, "stage": stage, "task_id": job["items"][0]["id"], "job_id": job["id"], "status": "queued"}


def batch_projection(job):
    statuses = [i["status"] for i in job["items"]]
    status = job["status"]
    if status == "failed":
        status = "completed_with_errors"
    return {"id": job["id"], "status": status, "created_by": job["created_by"],
            "created_at": timestamp(job["created_at"]), "finished_at": timestamp(job["finished_at"]),
            "progress": round(sum(i["progress"] for i in job["items"]) / len(job["items"])),
            "phase": next((i["step"] for i in job["items"] if i["status"] == "running"), status),
            "items": [i["payload"] for i in job["items"]],
            "results": [{**i["payload"], **i["result"], "item_id": i["id"], "status": i["status"],
                         "error": i["error_message"], "step": i["step"]} for i in job["items"]]}


def project_tasks(store, project_id, outputs_root):
    old = services.get_project_tasks(project_id, outputs_root)
    records = []
    for job in store.list(project_id, limit=-1):
        for item in job["items"]:
            if item["project_id"] != project_id:
                continue
            records.append({"task_id": item["id"], "job_id": job["id"], "project_id": project_id,
                "stage": item["payload"].get("stage", job["job_type"]), "status": item["status"],
                "created_at": timestamp(item["created_at"]), "finished_at": timestamp(item["finished_at"]),
                "started_at": timestamp(item["started_at"]), "message": item["error_message"] or item["step"] or item["status"],
                "error": item["error_message"], "progress": item["progress"], "pause_requested": bool(job["cancel_requested"] or item["cancel_requested"]),
                "retry_count": item["retry_count"]})
    ids = {r["task_id"] for r in records}
    records.extend(r for r in old["history"] if r["task_id"] not in ids)
    records.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    active = [r for r in records if r["status"] in ACTIVE]
    current = next((r for r in active if r["status"] == "running"), active[-1] if active else old["current"])
    return {**old, "current": current, "history": records[:100],
            "queued_count": sum(r["status"] == "queued" for r in active),
            "running_count": sum(r["status"] == "running" for r in active)}


def project_status(store, project_id, outputs_root):
    status = services.get_project_status(project_id, outputs_root)
    task_info = project_tasks(store, project_id, outputs_root)
    current = task_info["current"]
    latest = next((r for r in task_info["history"] if r.get("job_id")), None)
    if latest:
        status["task_status"] = latest["status"]
        if not current and not latest["stage"].startswith("subtitle_") and latest["status"] in {"failed", "cancelled"}:
            status["business_status"] = status["status"]
            status["status"] = "paused" if latest["status"] == "cancelled" else "failed"
            status["message"] = latest["message"]
    if current:
        status["business_status"] = status["status"]
        status["status"] = current.get("status", "running")
        status["job_id"] = current.get("job_id")
        if status["status"] != "running":
            status["message"] = current["message"]
    return status
