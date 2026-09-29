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
    overall_progress = round(sum(i["progress"] for i in job["items"]) / len(job["items"]))
    return {"id": job["id"], "status": status, "created_by": job["created_by"],
            "created_at": timestamp(job["created_at"]), "finished_at": timestamp(job["finished_at"]),
            "progress": overall_progress, "overall_progress": overall_progress,
            "phase": next((i["step"] for i in job["items"] if i["status"] == "running"), status),
            "items": [i["payload"] for i in job["items"]],
            "results": [{**i["payload"], **i["result"], "item_id": i["id"], "status": i["status"],
                         "error": i["error_message"], "step": i["step"],
                         "stage_progress": i["stage_progress"], "overall_progress": i["progress"],
                         "progress_owner": i["progress_owner"], "attempt": i["attempt"]}
                        for i in job["items"]]}


def project_tasks(store, project_id, outputs_root):
    old = services.get_project_tasks(project_id, outputs_root)
    records = []
    for job in store.list(project_id, limit=-1):
        for item in job["items"]:
            if item["project_id"] != project_id:
                continue
            records.append({"task_id": item["id"], "job_id": job["id"], "project_id": project_id,
                "job_type": item["payload"].get("stage", job["job_type"]),
                "stage": item["step"] or item["payload"].get("stage", job["job_type"]), "status": item["status"],
                "created_at": timestamp(item["created_at"]), "finished_at": timestamp(item["finished_at"]),
                "started_at": timestamp(item["started_at"]),
                "message": item["error_message"] or item.get("progress_message") or item["step"] or item["status"],
                "error": item["error_message"], "progress": item["progress"],
                "overall_progress": item["progress"], "stage_progress": item["stage_progress"],
                "progress_owner": item["progress_owner"], "attempt": item["attempt"],
                "pause_requested": bool(job["cancel_requested"] or item["cancel_requested"]),
                "retry_count": item["retry_count"]})
    ids = {r["task_id"] for r in records}
    records.extend(r for r in old["history"] if r["task_id"] not in ids)
    records.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    active = [r for r in records if r["status"] in ACTIVE]
    current = next((r for r in active if r["status"] == "running"), active[0] if active else old["current"])
    latest_managed_id = next((r["task_id"] for r in records if r.get("job_id")), None)
    current_managed_id = current.get("task_id") if current and current.get("job_id") else latest_managed_id
    for record in records:
        record["is_current"] = bool(record.get("job_id") and record["task_id"] == current_managed_id)
        record["is_historical"] = not record["is_current"]
        record["history_label"] = (
            "历史失败" if record["is_historical"] and record.get("status") == "failed"
            else "历史任务" if record["is_historical"]
            else "当前任务"
        )
    return {**old, "current": current, "history": records[:100],
            "queued_count": sum(r["status"] == "queued" for r in active),
            "running_count": sum(r["status"] == "running" for r in active)}


def _active_project_job_item(store, project_id):
    active = []
    for job in store.list(project_id, limit=-1):
        for item in job["items"]:
            if item["project_id"] == project_id and item["status"] in ACTIVE:
                active.append((job, item))
    if not active:
        return None
    return next((entry for entry in active if entry[1]["status"] == "running"), active[0])


def _latest_project_job_item(store, project_id):
    for job in store.list(project_id, limit=-1):
        for item in job["items"]:
            if item["project_id"] == project_id:
                return job, item
    return None


def get_project_runtime_status(store, project_id, outputs_root):
    """Return one authoritative runtime projection for list and detail APIs."""
    status = services.get_project_status(project_id, outputs_root)
    active = _active_project_job_item(store, project_id)
    if active:
        job, item = active
        if "progress" not in item or item["progress"] is None:
            raise RuntimeError(
                f"Active Job Item {item.get('id', '<unknown>')} is missing overall_progress"
            )
        overall_progress = int(item["progress"])
        stage_progress = int(item.get("stage_progress", 0))
        if not 0 <= overall_progress <= 100 or not 0 <= stage_progress <= 100:
            raise RuntimeError(f"Active Job Item {item['id']} contains invalid progress")
        status["business_status"] = status["status"]
        status["status"] = item["status"]
        status["task_status"] = item["status"]
        status["job_id"] = job["id"]
        status["item_id"] = item["id"]
        status["current_stage"] = item["step"] or item["payload"].get("stage", job["job_type"])
        status["stage"] = status["current_stage"]
        status["stage_progress"] = stage_progress
        status["overall_progress"] = overall_progress
        status["progress"] = overall_progress
        status["message"] = (
            item.get("error_message") or item.get("progress_message") or status["current_stage"]
        )
        status["attempt"] = item.get("attempt", 0)
        status["progress_owner"] = item.get("progress_owner", "")
        status["progress_source"] = "job_db"
    else:
        status["overall_progress"] = status.get("progress", 0)
        status["stage_progress"] = status.get("progress", 0)
        status["progress_source"] = "state"
        latest = _latest_project_job_item(store, project_id)
        if latest:
            _job, item = latest
            # Older batch-import state files can be business-complete while
            # retaining the subtitle-stage percentage.  The terminal Job Item
            # is the durable completion checkpoint used only to repair that
            # stale final projection; it never competes with an active item.
            if status.get("status") == "completed" and item["status"] == "completed" and item["progress"] == 100:
                status["progress"] = 100
                status["overall_progress"] = 100
                status["task_status"] = "completed"
                status["progress_source"] = "state_with_terminal_job"
    return status


def project_status(store, project_id, outputs_root):
    return get_project_runtime_status(store, project_id, outputs_root)
