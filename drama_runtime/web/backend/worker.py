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

# ``python -m web.backend.worker`` can be launched with drama_runtime as cwd.
# Add EVA's root before the entrypoint bootstrap and before business imports.
EVA_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(EVA_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(EVA_PROJECT_ROOT))
if __name__ == "__main__":
    from backend.bootstrap import bootstrap_environment
    from drama_runtime_config import export_drama_runtime_paths, resolve_drama_runtime_paths

    bootstrap_environment()
    export_drama_runtime_paths(resolve_drama_runtime_paths(project_root=EVA_PROJECT_ROOT))

from slicer.atomic_io import atomic_write_json, atomic_write_text
from slicer.execution_guard import acquire_guard, execution_fds
from slicer.process_control import (
    MediaExecutionCancelled,
    cleanup_orphan_media_processes,
    media_execution_context,
)
from slicer.state import load_state, mark_stage_failed, mark_stage_paused
from web.backend.job_store import JobStore
from web.backend import job_execution, services
from web.backend.tasks import TaskPaused

log = logging.getLogger(__name__)


def _process_context() -> str:
    return f"pid={os.getpid()} ppid={os.getppid()} pgid={os.getpgid(0)}"


def _write_process_identity(path: Path, *, service: str, startup_source: str) -> None:
    command = subprocess.run(
        ["ps", "-p", str(os.getpid()), "-o", "command="], capture_output=True, text=True, check=False
    ).stdout.strip()
    start_time = subprocess.run(
        ["ps", "-p", str(os.getpid()), "-o", "lstart="], capture_output=True, text=True, check=False
    ).stdout.strip()
    atomic_write_text(
        path,
        f"pid={os.getpid()}\nservice={service}\nroot={EVA_PROJECT_ROOT}\n"
        f"start_time={start_time}\ncommand={command}\nstartup_source={startup_source}\n",
    )


def resolve_worker_paths(*, project_root: Path, db=None, outputs=None, inputs=None):
    from drama_runtime_config import resolve_drama_runtime_paths

    return resolve_drama_runtime_paths(
        project_root=project_root,
        overrides={
            "auth_db": db,
            "job_db": db,
            "output_root": outputs,
            "input_root": inputs,
        },
    )


def validate_worker_paths(paths, *, contract_path=None):
    from drama_runtime_config import validate_worker_runtime_contract

    return validate_worker_runtime_contract(paths, contract_path=contract_path)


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
        self.supervisor_pid = int(os.getenv("DRAMA_SUPERVISOR_PID", "0") or 0)
        self.status_path = self.store.path.with_suffix(".worker-status.json")
        self.shutdown_reason = "normal"

    def _write_status(self, *, state="running"):
        atomic_write_json(
            self.status_path,
            {
                "service": "drama-worker",
                "state": state,
                "worker_id": self.id,
                "worker_pid": os.getpid(),
                "supervisor_pid": self.supervisor_pid,
                "heartbeat_at": time.time(),
                "project_root": str(EVA_PROJECT_ROOT),
                "shutdown_reason": self.shutdown_reason,
            },
        )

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
        try:
            payload = json.loads(self.status_path.read_text(encoding="utf-8")) if self.status_path.exists() else {}
            if int(payload.get("worker_pid") or 0) == os.getpid():
                self.status_path.unlink(missing_ok=True)
        except (OSError, ValueError, TypeError):
            pass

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
        media_context_token = None
        status, result, error, retryable = "completed", {}, None, False
        try:
            job_execution.ensure_batch_project(item, self.store, self.outputs_root, self.input_root)
            lock = services.acquire_project_task_lock(project_id=item["project_id"],
                stage=item["payload"].get("stage", item["job_type"]), outputs_root=self.outputs_root, task_id=item["id"])
            fds = (services._TASK_GUARDS[item["id"]],)
            if self.guard_fd is not None:
                fds += (self.guard_fd,)
            context_token = execution_fds.set(fds)
            control_path = self.outputs_root / item["project_id"] / "task_control.json"

            def media_cancel_requested():
                if self.store.is_cancelled(item):
                    return True
                try:
                    control = json.loads(control_path.read_text(encoding="utf-8"))
                    return control.get("task_id") == item["id"] and control.get("action") == "pause"
                except (FileNotFoundError, OSError, ValueError, TypeError):
                    return False

            media_context_token = media_execution_context.set(
                {
                    "job_id": item["job_id"],
                    "item_id": item["id"],
                    "project_id": item["project_id"],
                    "cancel_check": media_cancel_requested,
                    "registry_dir": Path(
                        os.getenv(
                            "DRAMA_MEDIA_PROCESS_REGISTRY_DIR",
                            str(self.store.path.with_suffix(".media-processes")),
                        )
                    ),
                }
            )
            with self.control_lock:
                self._clear_control(item)
                if self.store.is_cancelled(item):
                    raise TaskPaused("Cancelled before execution")
            result = self.handler(item, self.store, self.outputs_root, self.input_root) or {}
            if self.store.is_cancelled(item):
                raise TaskPaused("Cancelled by user")
        except (TaskPaused, MediaExecutionCancelled) as exc:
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
                if media_context_token is not None:
                    media_execution_context.reset(media_context_token)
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
                self.heartbeat_once()
            except Exception:
                log.exception("Heartbeat/update failed; execution guard prevents unsafe takeover")

    def heartbeat_once(self):
        """Renew liveness and propagate cancellation without owning business progress."""
        self._write_status()
        self.store.heartbeat(self.id, ttl=self.ttl)
        with self.control_lock:
            for item in self.store.running(self.id):
                if item["cancel_requested"] or item["job_cancel_requested"]:
                    atomic_write_json(
                        self.outputs_root / item["project_id"] / "task_control.json",
                        {"task_id": item["id"], "action": "pause"},
                    )

    def run(self):
        self.acquire()
        self._write_status()
        log.info("service=drama-worker event=started %s worker_id=%s slots=2 heartbeat=%ss ttl=%ss startup_source=%s",
                 _process_context(), self.id, self.heartbeat_interval, self.ttl, os.getenv("EVA_STARTUP_SOURCE", "direct"))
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
            shutdown_signal = self.shutdown_reason.removeprefix("signal_") if self.shutdown_reason.startswith("signal_") else "none"
            log.info("service=drama-worker event=shutdown %s signal=%s exit_code=0 shutdown_reason=%s",
                     _process_context(), shutdown_signal, self.shutdown_reason)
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
    from drama_runtime_config import export_drama_runtime_paths, log_drama_path_table, log_unexpected_databases

    paths = resolve_worker_paths(
        project_root=EVA_PROJECT_ROOT,
        db=args.db,
        outputs=args.outputs,
        inputs=args.input,
    )
    export_drama_runtime_paths(paths)
    outputs, inputs, db = paths.output_root, paths.input_root, paths.job_db
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log_drama_path_table(paths, role="Worker")
    log_unexpected_databases(paths)
    validate_worker_paths(paths)
    from web.backend.rule_repository import log_rule_repository_diagnostics

    log_rule_repository_diagnostics(paths, role="Worker")
    services.apply_runtime_settings()
    if args.supervise:
        return supervise(db, outputs, inputs)
    worker = Worker(JobStore(db), outputs_root=outputs, input_root=inputs)
    def stop_worker(sig, _frame):
        worker.shutdown_reason = f"signal_{signal.Signals(sig).name}"
        log.info("service=drama-worker event=signal %s signal=%s shutdown_reason=%s",
                 _process_context(), signal.Signals(sig).name, worker.shutdown_reason)
        worker.stop_event.set()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop_worker)
    worker.run()


def supervise(db, outputs, inputs):
    """Small local supervisor: restart crashed Worker, never Uvicorn's process."""
    try:
        fd = acquire_guard(Path(db).with_suffix(".supervisor.guard"))
    except BlockingIOError:
        log.info("Worker supervisor already running")
        return
    stopping = threading.Event()
    shutdown_reason = "normal"
    supervisor_pid_file = Path(os.environ["WORKBENCH_WORKER_PID_FILE"]) if os.getenv("WORKBENCH_WORKER_PID_FILE") else None
    child_pid_file = Path(os.environ["WORKBENCH_WORKER_CHILD_PID_FILE"]) if os.getenv("WORKBENCH_WORKER_CHILD_PID_FILE") else None
    if supervisor_pid_file:
        atomic_write_text(supervisor_pid_file, str(os.getpid()) + "\n")
        _write_process_identity(supervisor_pid_file.with_suffix(supervisor_pid_file.suffix + ".meta"),
                                service="drama-supervisor", startup_source=os.getenv("EVA_STARTUP_SOURCE", "direct"))
    child = None
    media_registry_dir = Path(db).with_suffix(".media-processes")
    def stop(sig, _frame):
        nonlocal shutdown_reason
        shutdown_reason = f"signal_{signal.Signals(sig).name}"
        log.info("service=drama-supervisor event=signal %s signal=%s shutdown_reason=%s",
                 _process_context(), signal.Signals(sig).name, shutdown_reason)
        stopping.set()
        if child is not None and child.poll() is None:
            child.terminate()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop)
    try:
        log.info("service=drama-supervisor event=started %s startup_source=%s",
                 _process_context(), os.getenv("EVA_STARTUP_SOURCE", "direct"))
        cleanup_orphan_media_processes(media_registry_dir, owner_pid=None)
        while not stopping.is_set():
            env = os.environ.copy()
            env["DRAMA_SUPERVISOR_PID"] = str(os.getpid())
            env["DRAMA_MEDIA_PROCESS_REGISTRY_DIR"] = str(media_registry_dir)
            child = subprocess.Popen([sys.executable, "-m", "web.backend.worker", "--db", str(db),
                                      "--outputs", str(outputs), "--input", str(inputs)], env=env)
            if child_pid_file:
                atomic_write_text(child_pid_file, str(child.pid) + "\n")
                command = subprocess.run(["ps", "-p", str(child.pid), "-o", "command="], capture_output=True, text=True).stdout.strip()
                started = subprocess.run(["ps", "-p", str(child.pid), "-o", "lstart="], capture_output=True, text=True).stdout.strip()
                atomic_write_text(child_pid_file.with_suffix(child_pid_file.suffix + ".meta"),
                                  f"pid={child.pid}\nservice=drama-worker-child\nroot={EVA_PROJECT_ROOT}\n"
                                  f"start_time={started}\ncommand={command}\nstartup_source={os.getenv('EVA_STARTUP_SOURCE', 'direct')}\n")
            log.info("service=drama-supervisor event=child_spawned %s child_pid=%s", _process_context(), child.pid)
            while child.poll() is None and not stopping.wait(0.2):
                pass
            if stopping.is_set() and child.poll() is None:
                try:
                    child.wait(timeout=float(os.getenv("DRAMA_WORKER_CHILD_TERM_GRACE", "15")))
                except subprocess.TimeoutExpired:
                    log.warning(
                        "service=drama-supervisor event=child_kill %s child_pid=%s signal=SIGKILL termination_reason=shutdown_timeout",
                        _process_context(), child.pid,
                    )
                    child.kill()
            code = child.wait()
            log.info("service=drama-supervisor event=child_exited %s child_pid=%s exit_code=%s shutdown_reason=%s",
                     _process_context(), child.pid, code, shutdown_reason)
            cleanup_orphan_media_processes(media_registry_dir, owner_pid=child.pid)
            if child_pid_file:
                child_pid_file.unlink(missing_ok=True)
                child_pid_file.with_suffix(child_pid_file.suffix + ".meta").unlink(missing_ok=True)
            if not stopping.is_set():
                log.warning("Worker exited (%s); restart in 5 seconds", code)
                stopping.wait(5)
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=float(os.getenv("DRAMA_WORKER_CHILD_TERM_GRACE", "15")))
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if child_pid_file:
            child_pid_file.unlink(missing_ok=True)
            child_pid_file.with_suffix(child_pid_file.suffix + ".meta").unlink(missing_ok=True)
        if supervisor_pid_file:
            supervisor_pid_file.unlink(missing_ok=True)
            supervisor_pid_file.with_suffix(supervisor_pid_file.suffix + ".meta").unlink(missing_ok=True)
        log.info("service=drama-supervisor event=shutdown %s exit_code=0 shutdown_reason=%s",
                 _process_context(), shutdown_reason)
        os.close(fd)


if __name__ == "__main__":
    main()
