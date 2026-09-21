"""Run with python -m web.backend.worker; independent of the HTTP server."""
from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import threading
import time
import uuid
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from slicer.atomic_io import atomic_write_json, atomic_write_text
from slicer.execution_guard import acquire_guard, execution_fds
from slicer.state import load_state, mark_stage_failed, mark_stage_paused
from web.backend.job_store import JobStore
from web.backend import job_execution, services
from web.backend.tasks import TaskPaused

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, store, *, outputs_root, input_root, handler=None, ttl=120, heartbeat=10):
        self.store = store
        self.outputs_root = Path(outputs_root).resolve()
        self.input_root = Path(input_root).resolve()
        self.handler = handler or job_execution.execute
        self.ttl = ttl
        self.heartbeat_interval = heartbeat
        self.id = f"{os.getpid()}-{uuid.uuid4().hex}"
        self.stop_event = threading.Event()
        self.guard_fd = None
        self.control_lock = threading.RLock()

    def acquire(self):
        self.guard_fd = acquire_guard(self.store.path.with_suffix(".worker.guard"))

    def _shutdown_whisper_process(self):
        try:
            from slicer.subtitle_gen.whisper_process import shutdown_whisper_process_service

            shutdown_whisper_process_service()
        except Exception:
            log.exception("Failed to shut down isolated Whisper process")

    def close(self):
        self._shutdown_whisper_process()
        try:
            from slicer.subtitle_gen.ocr_process import shutdown_ocr_process_service

            shutdown_ocr_process_service()
        except Exception:
            log.exception("Failed to shut down isolated OCR process")
        if self.guard_fd is not None:
            os.close(self.guard_fd)
            self.guard_fd = None

    def recover(self):
        if self.guard_fd is None:
            raise RuntimeError("Recovery requires exclusive worker guard")
        def safe(item):
            try:
                fd = acquire_guard(self.outputs_root / item["project_id"] / ".task.guard")
            except BlockingIOError:
                return False
            try:
                path = self.outputs_root / item["project_id"] / "task.lock"
                if path.exists():
                    try:
                        lock = json.loads(path.read_text())
                    except (ValueError, OSError):
                        lock = {"task_id": item["id"]}
                    if not isinstance(lock, dict):
                        lock = {"task_id": item["id"]}
                    if lock.get("task_id") != item["id"]:
                        return False
                    path.rename(path.with_name(f"task.lock.interrupted-{uuid.uuid4().hex}"))
                self._clear_control(item)
                return True
            finally:
                os.close(fd)
        for item in self.store.recover(safe):
            self._terminal_state(item, "failed", "Worker interrupted; queued for resume")
            services.finish_project_task_record(project_id=item["project_id"], task_id=item["id"],
                status="failed", error="Worker interrupted; queued for resume", outputs_root=self.outputs_root)

    def _terminal_state(self, item, status, error):
        stage = item["payload"].get("stage", "subtitle")
        if stage.startswith("subtitle_"):
            return
        path = self.outputs_root / item["project_id"] / "state.json"
        state = load_state(path, drama_id=item["project_id"])
        current = state.current_stage or ("preprocess" if stage in {"full", "preprocess"} else "subtitle")
        if status == "cancelled":
            mark_stage_paused(path, drama_id=item["project_id"], stage=current, message=error)
        else:
            mark_stage_failed(path, drama_id=item["project_id"], stage=current, error=error)

    def execute(self, item):
        lock = None
        context_token = None
        status, result, error, retryable = "completed", {}, None, False
        try:
            job_execution.ensure_batch_project(item, self.store, self.outputs_root, self.input_root)
            lock = services.acquire_project_task_lock(project_id=item["project_id"],
                stage=item["payload"].get("stage", item["job_type"]), outputs_root=self.outputs_root, task_id=item["id"])
            fds = (services._TASK_GUARDS[item["id"]],)
            if self.guard_fd is not None:
                fds += (self.guard_fd,)
            context_token = execution_fds.set(fds)
            with self.control_lock:
                self._clear_control(item)
                if self.store.is_cancelled(item):
                    raise TaskPaused("Cancelled before execution")
            result = self.handler(item, self.store, self.outputs_root, self.input_root) or {}
            if self.store.is_cancelled(item):
                raise TaskPaused("Cancelled by user")
        except TaskPaused as exc:
            status, error = "cancelled", exc
        except Exception as exc:
            status, error = "failed", exc
            retryable = job_execution.is_retryable(exc)
            log.exception("Job item %s failed", item["id"])
        finally:
            self.control_lock.acquire()
            try:
                if self.store.is_cancelled(item):
                    status, retryable, error = "cancelled", False, TaskPaused("Cancelled by user")
                if lock:
                    if error:
                        self._terminal_state(item, status, str(error))
                    services.finish_project_task_record(project_id=item["project_id"], task_id=item["id"],
                        status="paused" if status == "cancelled" else status, error=str(error) if error else None,
                        outputs_root=self.outputs_root)
                    services.release_project_task_lock(project_id=item["project_id"], task_id=item["id"], outputs_root=self.outputs_root)
                    lock = None
                    # DB lease still excludes claim until all file writes/cleanup finish.
                self.store.finish(item, status, result=result, error=error, retryable=retryable)
                if item["job_type"] == "batch_import":
                    from web.backend.job_api import batch_projection
                    atomic_write_json(self.outputs_root / ".batch_import_jobs" / f"{item['job_id']}.json",
                                      batch_projection(self.store.get(item["job_id"])))
            finally:
                if context_token is not None:
                    execution_fds.reset(context_token)
                if lock:
                    services.release_project_task_lock(project_id=item["project_id"], task_id=item["id"], outputs_root=self.outputs_root)
                self.control_lock.release()

    def _clear_control(self, item):
        path = self.outputs_root / item["project_id"] / "task_control.json"
        if path.exists():
            try:
                matches = json.loads(path.read_text()).get("task_id") == item["id"]
            except (ValueError, OSError):
                matches = True
            if matches:
                path.unlink(missing_ok=True)

    def tick(self):
        self.recover()
        return self.store.claim(self.id, ttl=self.ttl)

    def _heartbeat(self, finished):
        while not finished.wait(self.heartbeat_interval):
            try:
                self.store.heartbeat(self.id, ttl=self.ttl)
                with self.control_lock:
                    for item in self.store.running(self.id):
                        if item["cancel_requested"] or item["job_cancel_requested"]:
                            atomic_write_json(self.outputs_root / item["project_id"] / "task_control.json",
                                {"task_id": item["id"], "action": "pause"})
                        state_path = self.outputs_root / item["project_id"] / "state.json"
                        if state_path.exists():
                            state = json.loads(state_path.read_text())
                            self.store.progress(item, state.get("current_stage") or item["step"], state.get("progress", 0))
            except Exception:
                log.exception("Heartbeat/update failed; execution guard prevents unsafe takeover")

    def run(self):
        self.acquire()
        log.info("Worker %s started: slots=2 heartbeat=%ss ttl=%ss", self.id, self.heartbeat_interval, self.ttl)
        from web.backend.legacy_jobs import import_legacy
        import_legacy(self.store, self.outputs_root, self.input_root)
        heartbeat_finished = threading.Event()
        heartbeat = threading.Thread(target=self._heartbeat, args=(heartbeat_finished,), name="job-heartbeat")
        heartbeat.start()
        try:
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="job") as pool:
                futures = set()
                while not self.stop_event.is_set():
                    done = {f for f in futures if f.done()}
                    for future in done:
                        try:
                            future.result()
                        except Exception:
                            log.exception("Execution finalization failed; lease retained for recovery")
                            self.stop_event.set()
                    futures -= done
                    if len(futures) < 2:
                        item = self.tick()
                        if item:
                            futures.add(pool.submit(self.execute, item))
                            continue
                    self.stop_event.wait(0.25)
                # Unblock a task waiting on native inference before the pool's
                # context manager waits for active job threads to finish.
                self._shutdown_whisper_process()
                # Context manager drains active calls while heartbeat keeps renewing.
        finally:
            heartbeat_finished.set()
            heartbeat.join()
            self.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path)
    parser.add_argument("--outputs", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--supervise", action="store_true")
    args = parser.parse_args()
    # Use the same path resolver as the API. Import does not start a Worker.
    from web.backend.storage_paths import _resolve_storage_roots, _resolve_auth_db_path, _default_auth_db_path
    outputs, inputs = _resolve_storage_roots(outputs_root=args.outputs, input_root=args.input)
    db = _default_auth_db_path(outputs, inputs, _resolve_auth_db_path(args.db))
    services.apply_runtime_settings()
    logging.basicConfig(level=logging.INFO)
    if args.supervise:
        return supervise(db, outputs, inputs)
    worker = Worker(JobStore(db), outputs_root=outputs, input_root=inputs)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: worker.stop_event.set())
    worker.run()


def supervise(db, outputs, inputs):
    """Small local supervisor: restart crashed Worker, never Uvicorn's process."""
    try:
        fd = acquire_guard(Path(db).with_suffix(".supervisor.guard"))
    except BlockingIOError:
        log.info("Worker supervisor already running")
        return
    stopping = threading.Event()
    if os.getenv("WORKBENCH_WORKER_PID_FILE"):
        atomic_write_text(Path(os.environ["WORKBENCH_WORKER_PID_FILE"]), str(os.getpid()) + "\n")
    child = None
    def stop(*_):
        stopping.set()
        if child is not None and child.poll() is None:
            child.terminate()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop)
    try:
        while not stopping.is_set():
            child = subprocess.Popen([sys.executable, "-m", "web.backend.worker", "--db", str(db),
                                      "--outputs", str(outputs), "--input", str(inputs)])
            code = child.wait()
            if not stopping.is_set():
                log.warning("Worker exited (%s); restart in 5 seconds", code)
                stopping.wait(5)
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
