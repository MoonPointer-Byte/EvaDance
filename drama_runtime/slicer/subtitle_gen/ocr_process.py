from __future__ import annotations

import atexit
import logging
import multiprocessing
import os
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Callable


log = logging.getLogger(__name__)

DEFAULT_OCR_EXECUTION_TIMEOUT_SEC = 120.0
DEFAULT_OCR_QUEUE_TIMEOUT_SEC = 300.0
_PROCESS_STOP_GRACE_SEC = 0.75


class OCRError(RuntimeError):
    pass


class RetryableOCRError(OCRError):
    """An OCR infrastructure failure that the persistent Job system may retry."""


class OCRExecutionTimeout(RetryableOCRError, TimeoutError):
    pass


class OCRQueueTimeout(RetryableOCRError, TimeoutError):
    pass


class OCRProcessCrashed(RetryableOCRError, ConnectionError):
    pass


@dataclass
class _OCRRequest:
    lang: str
    image_path: Path
    execution_timeout_sec: float
    job_id: str | None = None
    project_id: str | None = None
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    started: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    state: str = "waiting_for_ocr"
    result: tuple[str, float] | None = None
    error: BaseException | None = None


def _ocr_process_main(connection: Connection) -> None:
    """Own all Paddle native state in a process that the parent can kill."""
    from slicer.subtitle_gen.ocr import _NativePaddleOCRRunner

    runners: dict[str, _NativePaddleOCRRunner] = {}
    try:
        while True:
            message = connection.recv()
            if message.get("action") == "stop":
                return
            request_id = str(message["request_id"])
            lang = str(message["lang"])
            try:
                runner = runners.get(lang)
                if runner is None:
                    runner = _NativePaddleOCRRunner(lang=lang)
                    runners[lang] = runner
                text, confidence = runner.recognize(Path(message["image_path"]))
                connection.send(
                    {
                        "request_id": request_id,
                        "ok": True,
                        "text": text,
                        "confidence": float(confidence),
                    }
                )
            except BaseException as exc:
                connection.send(
                    {
                        "request_id": request_id,
                        "ok": False,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    }
                )
    except (EOFError, BrokenPipeError, OSError):
        return
    finally:
        connection.close()


class OCRProcessService:
    """Single-process FIFO OCR executor with a killable per-call deadline."""

    def __init__(
        self,
        *,
        process_target: Callable[[Connection], None] = _ocr_process_main,
        mp_context=None,
    ) -> None:
        self._process_target = process_target
        self._mp = mp_context or multiprocessing.get_context("spawn")
        self._queue: queue.Queue[_OCRRequest | None] = queue.Queue()
        self._lock = threading.RLock()
        self._process_lock = threading.RLock()
        self._dispatcher: threading.Thread | None = None
        self._process = None
        self._connection: Connection | None = None
        self._closed = False
        self._waiting = 0
        self._active_request_id: str | None = None
        self._active_state = "idle"
        self._generation = 0

    def recognize(
        self,
        *,
        lang: str,
        image_path: Path,
        execution_timeout_sec: float = DEFAULT_OCR_EXECUTION_TIMEOUT_SEC,
        queue_timeout_sec: float | None = DEFAULT_OCR_QUEUE_TIMEOUT_SEC,
    ) -> tuple[str, float]:
        if execution_timeout_sec <= 0:
            raise ValueError("OCR execution timeout must be greater than zero")
        if queue_timeout_sec is not None and queue_timeout_sec <= 0:
            raise ValueError("OCR queue timeout must be greater than zero")
        from slicer.process_control import media_execution_context

        lifecycle = media_execution_context.get()
        request = _OCRRequest(
            lang=lang,
            image_path=Path(image_path).resolve(),
            execution_timeout_sec=float(execution_timeout_sec),
            job_id=lifecycle.get("job_id"),
            project_id=lifecycle.get("project_id"),
        )
        with self._lock:
            if self._closed:
                raise OCRProcessCrashed("OCR process service is closed")
            self._ensure_dispatcher_locked()
            self._waiting += 1
            self._queue.put(request)
            log.info(
                "service=drama-ocr event=queued pid=%s job_id=%s project_id=%s request_id=%s waiting=%s",
                os.getpid(), request.job_id or "-", request.project_id or "-", request.request_id, self._waiting,
            )
        if not request.started.wait(queue_timeout_sec):
            with request.lock:
                if request.state == "waiting_for_ocr":
                    request.state = "cancelled"
                    with self._lock:
                        self._waiting = max(0, self._waiting - 1)
                    log.warning(
                        "service=drama-ocr event=queue_timeout pid=%s job_id=%s project_id=%s request_id=%s reason=queue_timeout",
                        os.getpid(), request.job_id or "-", request.project_id or "-", request.request_id,
                    )
                    raise OCRQueueTimeout(
                        f"Timed out waiting {queue_timeout_sec:g}s for the single OCR execution slot"
                    )
            # The dispatcher won the race and execution timeout now owns the deadline.
            request.started.wait()
        request.done.wait()
        if request.error is not None:
            raise request.error
        if request.result is None:
            raise OCRProcessCrashed("OCR process returned no result")
        return request.result

    def snapshot(self) -> dict[str, object]:
        # Do not wait on ``_process_lock`` here: the dispatcher deliberately
        # owns it while polling a potentially hung native call.
        with self._lock:
            process = self._process
            return {
                "state": self._active_state,
                "waiting_count": self._waiting,
                "active_request_id": self._active_request_id,
                "process_pid": process.pid if process is not None and process.is_alive() else None,
                "process_generation": self._generation,
            }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._queue.put(None)
        self._stop_process(force=True)
        dispatcher = self._dispatcher
        if dispatcher is not None and dispatcher is not threading.current_thread():
            dispatcher.join(timeout=_PROCESS_STOP_GRACE_SEC + 1)

    def _ensure_dispatcher_locked(self) -> None:
        if self._dispatcher is not None and self._dispatcher.is_alive():
            return
        self._dispatcher = threading.Thread(
            target=self._dispatch,
            name="ocr-process-dispatcher",
            daemon=True,
        )
        self._dispatcher.start()

    def _dispatch(self) -> None:
        while True:
            request = self._queue.get()
            if request is None:
                return
            with self._lock:
                closed = self._closed
            if closed:
                with self._lock:
                    self._waiting = max(0, self._waiting - 1)
                request.error = OCRProcessCrashed("OCR process service is closed")
                request.state = "failed"
                request.started.set()
                request.done.set()
                continue
            with request.lock:
                if request.state == "cancelled":
                    continue
                request.state = "ocr_processing"
                with self._lock:
                    self._waiting = max(0, self._waiting - 1)
                    self._active_request_id = request.request_id
                    self._active_state = "ocr_processing"
                request.started.set()
            try:
                request.result = self._execute(request)
                log.info(
                    "service=drama-ocr event=inference_completed pid=%s job_id=%s project_id=%s request_id=%s",
                    os.getpid(), request.job_id or "-", request.project_id or "-", request.request_id,
                )
            except BaseException as exc:
                request.error = exc
                log.warning(
                    "service=drama-ocr event=inference_failed pid=%s job_id=%s project_id=%s request_id=%s reason=%s",
                    os.getpid(), request.job_id or "-", request.project_id or "-", request.request_id, type(exc).__name__,
                )
            finally:
                with request.lock:
                    request.state = "completed" if request.error is None else "failed"
                with self._lock:
                    self._active_request_id = None
                    self._active_state = "idle"
                request.done.set()

    def _execute(self, request: _OCRRequest) -> tuple[str, float]:
        self._ensure_process()
        log.info(
            "service=drama-ocr event=inference_started pid=%s job_id=%s project_id=%s request_id=%s isolate_pid=%s",
            os.getpid(), request.job_id or "-", request.project_id or "-", request.request_id,
            self._process.pid if self._process is not None else "-",
        )
        with self._process_lock:
            process = self._process
            connection = self._connection
            if process is None or connection is None or not process.is_alive():
                self._stop_process_locked(force=True)
                raise OCRProcessCrashed("OCR process exited before execution")
            try:
                connection.send(
                    {
                        "action": "recognize",
                        "request_id": request.request_id,
                        "lang": request.lang,
                        "image_path": str(request.image_path),
                    }
                )
            except (EOFError, BrokenPipeError, ConnectionError, OSError) as exc:
                self._stop_process_locked(force=True)
                raise OCRProcessCrashed(
                    f"PaddleOCR process pid={process.pid} exited before execution: {exc}"
                ) from exc
        pid = process.pid
        try:
            deadline = time.monotonic() + request.execution_timeout_sec
            ready = False
            while not ready:
                with self._lock:
                    closed = self._closed
                if closed:
                    raise OCRProcessCrashed("OCR process service closed during execution")
                with self._process_lock:
                    replaced = self._process is not process
                if replaced:
                    raise OCRProcessCrashed("OCR process was terminated during execution")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    log.error(
                        "OCR execution timed out after %.1fs; terminating process pid=%s request=%s",
                        request.execution_timeout_sec,
                        pid,
                        request.request_id,
                    )
                    self._stop_process(force=True)
                    raise OCRExecutionTimeout(
                        f"PaddleOCR execution exceeded {request.execution_timeout_sec:g}s; "
                        "the isolated OCR process was terminated and will be rebuilt"
                    )
                ready = connection.poll(min(0.1, remaining))
            response = connection.recv()
        except OCRExecutionTimeout:
            raise
        except (EOFError, BrokenPipeError, ConnectionError, OSError) as exc:
            self._stop_process(force=True)
            raise OCRProcessCrashed(
                f"PaddleOCR process pid={pid} exited during execution: {exc}"
            ) from exc
        if response.get("request_id") != request.request_id:
            self._stop_process(force=True)
            raise OCRProcessCrashed("PaddleOCR process returned a mismatched response")
        if not response.get("ok"):
            raise OCRError(
                f"PaddleOCR {response.get('error_type', 'error')}: {response.get('error', '')}".strip()
            )
        return str(response.get("text", "")), float(response.get("confidence", 0.0))

    def _ensure_process(self) -> None:
        with self._process_lock:
            if self._process is not None and self._process.is_alive() and self._connection is not None:
                return
            self._stop_process_locked(force=True)
            parent_connection, child_connection = self._mp.Pipe()
            process = self._mp.Process(
                target=self._process_target,
                args=(child_connection,),
                name="paddle-ocr-isolate",
                daemon=True,
            )
            process.start()
            child_connection.close()
            self._process = process
            self._connection = parent_connection
            self._generation += 1
            log.info(
                "service=drama-ocr event=isolate_started pid=%s ppid=%s job_id=%s project_id=%s request_id=%s generation=%s",
                process.pid, os.getpid(), "-", "-", self._active_request_id or "-", self._generation,
            )

    def _stop_process(self, *, force: bool) -> None:
        with self._process_lock:
            self._stop_process_locked(force=force)

    def _stop_process_locked(self, *, force: bool) -> None:
        process, connection = self._process, self._connection
        self._process = None
        self._connection = None
        if connection is not None:
            if not force:
                try:
                    connection.send({"action": "stop"})
                except (BrokenPipeError, EOFError, OSError):
                    pass
            connection.close()
        if process is None:
            return
        if process.is_alive():
            process.terminate()
            process.join(_PROCESS_STOP_GRACE_SEC)
        if process.is_alive():
            process.kill()
            process.join(_PROCESS_STOP_GRACE_SEC)
        else:
            process.join(timeout=0)
        if process.is_alive():
            log.error("service=drama-ocr event=isolate_stop_failed pid=%s reason=still_alive", process.pid)
        else:
            log.info(
                "service=drama-ocr event=isolate_stopped pid=%s exit_code=%s reason=%s",
                process.pid, process.exitcode, "forced" if force else "normal",
            )


_SERVICE_LOCK = threading.Lock()
_SERVICE: OCRProcessService | None = None


def get_ocr_process_service() -> OCRProcessService:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = OCRProcessService()
        return _SERVICE


def shutdown_ocr_process_service() -> None:
    global _SERVICE
    with _SERVICE_LOCK:
        service, _SERVICE = _SERVICE, None
    if service is not None:
        service.close()


def ocr_process_diagnostics() -> dict[str, object]:
    with _SERVICE_LOCK:
        service = _SERVICE
    if service is None:
        return {
            "state": "idle",
            "waiting_count": 0,
            "active_request_id": None,
            "process_pid": None,
            "process_generation": 0,
        }
    return service.snapshot()


atexit.register(shutdown_ocr_process_service)
