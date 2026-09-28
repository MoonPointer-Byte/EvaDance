"""One-way, conservative import of pre-queue execution records."""
from __future__ import annotations
import json
import os
import time
import uuid
from pathlib import Path

from slicer.atomic_io import atomic_write_json
from web.backend import services


def pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return None
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def import_legacy(store, outputs_root, input_root):
    """Never guess lost full-pipeline options or seize an unidentified live lock."""
    known = {i["id"] for j in store.list(limit=-1) for i in j["items"]}
    for path in (outputs_root / ".batch_import_jobs").glob("*.json"):
        try:
            job = json.loads(path.read_text())
            if job.get("status") not in {"pending", "running"}:
                continue
            try:
                existing_job = store.get(job["id"])
                for existing_item in existing_job["items"]:
                    old_path = outputs_root / existing_item["project_id"] / "task.lock"
                    if old_path.exists():
                        old_lock = services._read_lock(old_path)
                        if old_lock.get("task_id") != existing_item["id"] and pid_alive(old_lock.get("pid")) is False:
                            old_path.rename(old_path.with_name(f"task.lock.legacy-{uuid.uuid4().hex}"))
                continue
            except FileNotFoundError:
                pass
            results = {str(r.get("drama_id")): r for r in job.get("results", [])}
            items = []
            unsafe = False
            for position, source in enumerate(job["items"]):
                result = results.get(str(source["drama_id"]), {})
                project_id = result.get("project_id") or f"batch-{job['id'][:12]}-{position}"
                lock_path = outputs_root / project_id / "task.lock"
                if lock_path.exists() and pid_alive(services._read_lock(lock_path).get("pid")) is not False:
                    unsafe = True
                items.append({**source, "stage": "batch_import", "project_id": project_id,
                              "adopt_legacy": bool(result.get("project_id")), "legacy_result": result})
            if unsafe:
                continue
            imported = store.submit("batch_import", items, job_id=job["id"], created_by=job.get("created_by"))
            with store.transaction() as conn:
                for item in imported["items"]:
                    prior = item["payload"]["legacy_result"]
                    # Legacy 'completed' did not guarantee final JSON; verify again, no recopy.
                    if prior.get("status") == "duplicate":
                        conn.execute(
                            "UPDATE job_items SET status='completed',progress=100,stage_progress=100,"
                            "progress_owner='legacy_import',progress_attempt=attempt,result=? WHERE id=?",
                            (json.dumps(prior), item["id"]),
                        )
                    store._event(conn, imported["id"], item["id"], "interrupted", "Imported legacy batch checkpoint")
                store._aggregate(conn, imported["id"])
            for item in imported["items"]:
                lock_path = outputs_root / item["project_id"] / "task.lock"
                if lock_path.exists():
                    lock_path.rename(lock_path.with_name(f"task.lock.legacy-{uuid.uuid4().hex}"))
            known.update(i["id"] for i in imported["items"])
        except (ValueError, KeyError, OSError):
            # Corrupt legacy input remains untouched for manual inspection.
            continue
    for path in outputs_root.glob("*/task.lock"):
        lock = services._read_lock(path)
        if lock.get("task_id") in known or pid_alive(lock.get("pid")) is not False:
            continue
        project_id = path.parent.name
        stage = lock.get("stage", "unknown")
        # Only these old jobs have fully reconstructible parameters and safe resume semantics.
        resumable = stage in {"preprocess", "subtitle"}
        stable_id = uuid.uuid5(uuid.NAMESPACE_URL, f"{outputs_root.resolve()}/{project_id}/{lock.get('task_id', 'legacy')}").hex
        try:
            imported = store.get(stable_id)
        except FileNotFoundError:
            imported = store.submit(stage, [{"project_id": project_id, "stage": stage, "options": {"force": False}}], job_id=stable_id)
        with store.transaction() as conn:
            item = imported["items"][0]
            store._event(conn, imported["id"], item["id"], "interrupted", "Legacy process is dead")
            if not resumable:
                conn.execute("UPDATE job_items SET status='failed',error_code='LegacyParametersMissing',error_message=?,finished_at=? WHERE id=?",
                             ("旧任务未保存完整参数，请重新提交；已保留现有产物", time.time(), item["id"]))
                store._aggregate(conn, imported["id"])
        services.finish_project_task_record(project_id=project_id, task_id=str(lock.get("task_id", "legacy")),
            status="failed", error="Migrated interrupted task", outputs_root=outputs_root)
        path.rename(path.with_name(f"task.lock.legacy-{uuid.uuid4().hex}"))
