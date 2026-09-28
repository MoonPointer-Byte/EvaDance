from __future__ import annotations

import json
import logging
import os
import re
import signal
import subprocess
import threading
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

from .execution_guard import child_guard_options


log = logging.getLogger(__name__)

DEFAULT_FFPROBE_TIMEOUT_SEC = 60.0
DEFAULT_LIGHTWEIGHT_FFMPEG_TIMEOUT_SEC = 900.0
DEFAULT_FFMPEG_TIMEOUT_SEC = 3600.0
DEFAULT_RENDER_TIMEOUT_SEC = 7200.0
DEFAULT_TERMINATION_GRACE_SEC = 10.0


class MediaExecutionError(RuntimeError):
    """Base error for one isolated media subprocess."""


class RetryableMediaError(MediaExecutionError, ConnectionError):
    """An external/transient media I/O failure eligible for existing retry policy."""


class PermanentMediaError(MediaExecutionError):
    """A deterministic media/codec/argument failure."""


class MediaExecutionTimeout(MediaExecutionError, TimeoutError):
    def __init__(self, message: str, *, timeout_sec: float, termination_signal: int | None) -> None:
        super().__init__(message)
        self.timeout_sec = timeout_sec
        self.termination_signal = termination_signal


class MediaExecutionCancelled(MediaExecutionError):
    """The existing Job cancellation request stopped a media subprocess."""


# Set by Worker.execute in the job thread. Direct CLI/API uses safely fall back
# to anonymous context while keeping the same timeout and process-group rules.
media_execution_context: ContextVar[dict[str, Any]] = ContextVar(
    "media_execution_context", default={}
)


def _positive_float(value: float | int | str | None, fallback: float) -> float:
    try:
        parsed = float(value) if value is not None else fallback
    except (TypeError, ValueError):
        return fallback
    return parsed if parsed > 0 else fallback


def _iso_timestamp(value: float | None = None) -> str:
    return datetime.fromtimestamp(value or time.time(), tz=timezone.utc).isoformat()


def _safe_command_summary(command: list[str], limit: int = 800) -> str:
    secret_flags = {
        "--token", "-token", "--password", "-password", "--api-key", "--apikey",
        "-authorization", "--authorization", "-headers", "--headers",
    }
    summary: list[str] = []
    redact_next = False
    for raw in command:
        item = str(raw)
        lowered = item.lower()
        if redact_next:
            summary.append("<redacted>")
            redact_next = False
            continue
        if lowered in secret_flags:
            summary.append(item)
            redact_next = True
            continue
        item = re.sub(r"(?i)(access_token|token|password|api_key|apikey|secret)=([^&\s]+)", r"\1=<redacted>", item)
        item = re.sub(r"(https?://)[^/@\s]+@", r"\1<redacted>@", item)
        summary.append(item.replace("\n", " ").replace("\r", " "))
    value = " ".join(summary)
    return value if len(value) <= limit else f"{value[:limit]}...<truncated>"


def _safe_path_value(value: Path | str | None) -> str:
    if value is None:
        return "-"
    text = str(value)
    if text.startswith(("http://", "https://")):
        parsed = urlsplit(text)
        host = parsed.hostname or ""
        if parsed.port:
            host = f"{host}:{parsed.port}"
        return urlunsplit((parsed.scheme, host, parsed.path, "<redacted>" if parsed.query else "", ""))
    return text


def _discard_partial_output(value: Path | str | None, *, cwd: Path | str | None) -> None:
    if value is None or str(value).startswith(("http://", "https://")):
        return
    path = Path(value)
    if not path.is_absolute() and cwd is not None:
        path = Path(cwd) / path
    try:
        if path.is_file() or path.is_symlink():
            path.unlink()
            log.warning(
                "service=drama-media event=partial_output_removed output_path=%s termination_reason=abnormal_exit",
                _safe_path_value(path),
            )
    except OSError:
        log.exception(
            "service=drama-media event=partial_output_cleanup_failed output_path=%s",
            _safe_path_value(path),
        )


def _process_identity(pid: int) -> dict[str, str]:
    try:
        started = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart="],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        ).stdout.strip()
        command = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        ).stdout.strip()
        return {"process_started": started, "process_command": command[:1000]}
    except (OSError, subprocess.SubprocessError):
        return {"process_started": "", "process_command": ""}


def _write_registry_entry(
    registry_dir: Path | None,
    *,
    process: subprocess.Popen[str],
    pgid: int,
    context: dict[str, Any],
    operation: str,
    command_summary: str,
) -> Path | None:
    if registry_dir is None:
        return None
    registry_dir.mkdir(parents=True, exist_ok=True)
    target = registry_dir / f"{os.getpid()}-{process.pid}.json"
    temporary = target.with_suffix(f".json.tmp-{os.getpid()}-{threading.get_ident()}")
    payload = {
        "owner_pid": os.getpid(),
        "media_pid": process.pid,
        "pgid": pgid,
        "job_id": context.get("job_id"),
        "item_id": context.get("item_id"),
        "project_id": context.get("project_id"),
        "service": context.get("service", "drama-media"),
        "runner_type": context.get("runner_type", "media"),
        "operation": operation,
        "command_summary": command_summary,
        "registered_at": _iso_timestamp(),
        **_process_identity(process.pid),
    }
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, target)
    return target


def _cancel_requested(context: dict[str, Any]) -> bool:
    callback = context.get("cancel_check")
    if not callable(callback):
        return False
    try:
        return bool(callback())
    except Exception:
        log.exception(
            "service=drama-media event=cancel_check_failed job_id=%s project_id=%s",
            context.get("job_id", "-"),
            context.get("project_id", "-"),
        )
        return False


def _terminate_process_group(
    process: subprocess.Popen[str],
    *,
    grace_sec: float,
    service: str = "drama-media",
    pgid: int | None = None,
) -> int | None:
    """TERM, grace, KILL and always reap the direct process."""
    signal_name = "none"
    signal_number: int | None = None
    try:
        group = pgid or process.pid
        if os.name == "posix":
            try:
                os.killpg(group, signal.SIGTERM)
                signal_name = "SIGTERM"
                signal_number = signal.SIGTERM
            except ProcessLookupError:
                pass
        elif process.poll() is None:
            try:
                process.terminate()
                signal_name = "SIGTERM"
                signal_number = signal.SIGTERM
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + grace_sec
        try:
            process.wait(timeout=max(0.01, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
        while os.name == "posix" and time.monotonic() < deadline:
            try:
                os.killpg(group, 0)
            except ProcessLookupError:
                return signal_number
            time.sleep(0.02)
        if process.poll() is None or os.name == "posix":
            if os.name == "posix":
                try:
                    os.killpg(group, signal.SIGKILL)
                except ProcessLookupError:
                    return signal_number
            else:
                process.kill()
            signal_name = "SIGKILL"
            signal_number = signal.SIGKILL
        if process.poll() is None:
            process.wait()
        return signal_number
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        log.info(
            "service=%s event=process_group_reaped pid=%s pgid=%s signal=%s exit_code=%s",
            service, process.pid,
            (pgid or process.pid) if os.name == "posix" else "-",
            signal_name,
            process.returncode,
        )


_RETRYABLE_DIAGNOSTICS = (
    "input/output error",
    "resource temporarily unavailable",
    "connection reset",
    "connection timed out",
    "network is unreachable",
    "network is down",
    "stale file handle",
    "device or resource busy",
    "temporarily unavailable",
    "server returned 5",
    "http error 429",
)


def _failure_for(*, returncode: int, diagnostic: str, operation: str) -> MediaExecutionError:
    detail = diagnostic.strip()[-4000:] or "no diagnostic output"
    message = f"Media process {operation} failed with exit code {returncode}: {detail}"
    if any(marker in detail.lower() for marker in _RETRYABLE_DIAGNOSTICS):
        return RetryableMediaError(message)
    return PermanentMediaError(message)


def run_media_process(
    command: list[str],
    *,
    timeout_sec: float,
    termination_grace_sec: float = DEFAULT_TERMINATION_GRACE_SEC,
    operation: str = "ffmpeg",
    source_path: Path | str | None = None,
    output_path: Path | str | None = None,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    output_line_callback: Callable[[str], None] | None = None,
    process_callback: Callable[[subprocess.Popen[str] | None], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    timeout_sec = _positive_float(timeout_sec, DEFAULT_FFMPEG_TIMEOUT_SEC)
    grace_sec = _positive_float(termination_grace_sec, DEFAULT_TERMINATION_GRACE_SEC)
    context = dict(media_execution_context.get())
    service = str(context.get("service") or "drama-media")
    runner_type = str(context.get("runner_type") or "media")
    if _cancel_requested(context):
        raise MediaExecutionCancelled("Media execution cancelled before process start")
    command_summary = _safe_command_summary(command)
    started_wall = time.time()
    started_mono = time.monotonic()
    deadline = started_mono + timeout_sec
    configured_deadline = context.get("deadline_monotonic")
    if isinstance(configured_deadline, (int, float)):
        deadline = min(deadline, float(configured_deadline))
    effective_timeout_sec = max(0.0, deadline - started_mono)
    if effective_timeout_sec <= 0:
        log.info(
            "service=%s event=finished runner_type=%s timestamp=%s pid=- pgid=- owner_pid=%s "
            "job_id=%s item_id=%s project_id=%s operation=%s source_path=%s output_path=%s "
            "started_at=%s finished_at=%s duration_sec=0.000 exit_code=- timeout=true cancel=false "
            "signal=- termination_reason=hard_timeout_before_start",
            service, runner_type, _iso_timestamp(started_wall), os.getpid(),
            context.get("job_id", "-"), context.get("item_id", "-"), context.get("project_id", "-"),
            operation, _safe_path_value(source_path), _safe_path_value(output_path),
            _iso_timestamp(started_wall), _iso_timestamp(),
        )
        raise MediaExecutionTimeout(
            f"Media process {operation} exceeded its job deadline before process start",
            timeout_sec=0.0,
            termination_signal=None,
        )
    process: subprocess.Popen[str] | None = None
    registry_entry: Path | None = None
    timed_out = False
    cancelled = False
    termination_reason = "completed"
    termination_signal: int | None = None
    stdout = ""
    stderr = ""
    output_lines: list[str] = []
    reader: threading.Thread | None = None
    pgid: int | None = None

    def _read_output() -> None:
        if process is None or process.stdout is None:
            return
        try:
            for raw in iter(process.stdout.readline, ""):
                output_lines.append(raw)
                if output_line_callback is not None:
                    line = raw.rstrip("\r\n")
                    if line:
                        try:
                            output_line_callback(line)
                        except Exception:
                            log.exception(
                                "service=%s event=output_callback_failed runner_type=%s job_id=%s project_id=%s",
                                service, runner_type, context.get("job_id", "-"), context.get("project_id", "-"),
                            )
        finally:
            process.stdout.close()
    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=(os.name == "posix"),
            close_fds=True,
            **child_guard_options(),
        )
        pgid = os.getpgid(process.pid) if os.name == "posix" else process.pid
        if process_callback is not None:
            process_callback(process)
        reader = threading.Thread(
            target=_read_output,
            name=f"media-output-{process.pid}",
            daemon=True,
        )
        reader.start()
        registry_value = context.get("registry_dir") or os.getenv("DRAMA_MEDIA_PROCESS_REGISTRY_DIR")
        registry_entry = _write_registry_entry(
            Path(registry_value).resolve() if registry_value else None,
            process=process,
            pgid=pgid,
            context=context,
            operation=operation,
            command_summary=command_summary,
        )
        log.info(
            "service=%s event=started runner_type=%s timestamp=%s pid=%s pgid=%s owner_pid=%s job_id=%s item_id=%s "
            "project_id=%s operation=%s source_path=%s output_path=%s command=%s started_at=%s "
            "timeout_sec=%s",
            service, runner_type, _iso_timestamp(started_wall), process.pid, pgid, os.getpid(), context.get("job_id", "-"), context.get("item_id", "-"),
            context.get("project_id", "-"), operation, _safe_path_value(source_path), _safe_path_value(output_path),
            command_summary, _iso_timestamp(started_wall), effective_timeout_sec,
        )
        while True:
            if _cancel_requested(context):
                cancelled = True
                termination_reason = "job_cancelled"
                termination_signal = _terminate_process_group(
                    process, grace_sec=grace_sec, service=service, pgid=pgid
                )
                raise MediaExecutionCancelled(
                    f"Media process {operation} cancelled for job {context.get('job_id', '-')}"
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                termination_reason = "hard_timeout"
                termination_signal = _terminate_process_group(
                    process, grace_sec=grace_sec, service=service, pgid=pgid
                )
                raise MediaExecutionTimeout(
                    f"Media process {operation} exceeded hard timeout {effective_timeout_sec:g}s",
                    timeout_sec=effective_timeout_sec,
                    termination_signal=termination_signal,
                )
            try:
                process.wait(timeout=min(0.2, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        if reader is not None:
            reader.join(timeout=2)
        stdout = "".join(output_lines)
        if process.returncode != 0:
            termination_reason = "nonzero_exit"
            _terminate_process_group(process, grace_sec=grace_sec, service=service, pgid=pgid)
            raise _failure_for(
                returncode=int(process.returncode or 0),
                diagnostic=stderr or stdout,
                operation=operation,
            )
        if os.name == "posix" and pgid is not None:
            try:
                os.killpg(pgid, 0)
            except ProcessLookupError:
                pass
            else:
                termination_reason = "orphan_descendant"
                termination_signal = _terminate_process_group(
                    process, grace_sec=grace_sec, service=service, pgid=pgid
                )
                raise PermanentMediaError(
                    f"Media process {operation} exited while child processes remained"
                )
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    except FileNotFoundError as exc:
        termination_reason = "executable_not_found"
        raise PermanentMediaError(f"Media executable not found: {command[0]}") from exc
    finally:
        finished_wall = time.time()
        if reader is not None and reader.is_alive():
            reader.join(timeout=2)
        stdout = stdout or "".join(output_lines)
        if process is not None and termination_reason != "completed":
            _discard_partial_output(output_path, cwd=cwd)
        if registry_entry is not None:
            registry_entry.unlink(missing_ok=True)
        if process_callback is not None:
            try:
                process_callback(None)
            except Exception:
                log.exception(
                    "service=%s event=process_callback_failed runner_type=%s job_id=%s project_id=%s",
                    service, runner_type, context.get("job_id", "-"), context.get("project_id", "-"),
                )
        log.info(
            "service=%s event=finished runner_type=%s timestamp=%s pid=%s pgid=%s owner_pid=%s job_id=%s item_id=%s "
            "project_id=%s operation=%s source_path=%s output_path=%s started_at=%s finished_at=%s "
            "duration_sec=%.3f exit_code=%s timeout=%s cancel=%s signal=%s termination_reason=%s",
            service, runner_type, _iso_timestamp(finished_wall), process.pid if process else "-",
            (process.pid if process and os.name == "posix" else "-"),
            os.getpid(), context.get("job_id", "-"), context.get("item_id", "-"),
            context.get("project_id", "-"), operation, _safe_path_value(source_path), _safe_path_value(output_path),
            _iso_timestamp(started_wall), _iso_timestamp(finished_wall), finished_wall - started_wall,
            process.returncode if process else "-", str(timed_out).lower(), str(cancelled).lower(),
            signal.Signals(termination_signal).name if termination_signal else "-", termination_reason,
        )


def run_ffmpeg(
    command: list[str],
    *,
    timeout_sec: float = DEFAULT_FFMPEG_TIMEOUT_SEC,
    termination_grace_sec: float = DEFAULT_TERMINATION_GRACE_SEC,
    operation: str = "ffmpeg",
    source_path: Path | str | None = None,
    output_path: Path | str | None = None,
    cwd: Path | str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run FFmpeg/ffprobe with bounded concurrency and a killable deadline."""
    with _FFMPEG_SLOTS:
        return run_media_process(
            command,
            timeout_sec=timeout_sec,
            termination_grace_sec=termination_grace_sec,
            operation=operation,
            source_path=source_path,
            output_path=output_path,
            cwd=cwd,
        )


def cleanup_orphan_media_processes(
    registry_dir: Path,
    *,
    owner_pid: int | None = None,
    termination_grace_sec: float = DEFAULT_TERMINATION_GRACE_SEC,
) -> list[int]:
    """Kill validated media process groups left by a dead Worker owner."""
    cleaned: list[int] = []
    if not registry_dir.exists():
        return cleaned
    for entry in registry_dir.glob("*.json"):
        try:
            payload = json.loads(entry.read_text(encoding="utf-8"))
            registered_owner = int(payload["owner_pid"])
            media_pid = int(payload["media_pid"])
            pgid = int(payload["pgid"])
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            log.warning("service=drama-supervisor event=invalid_media_registry path=%s", entry)
            continue
        if owner_pid is not None and registered_owner != owner_pid:
            continue
        if owner_pid is None:
            try:
                os.kill(registered_owner, 0)
                continue
            except ProcessLookupError:
                pass
            except PermissionError:
                continue
        current = _process_identity(media_pid)
        if not current["process_started"]:
            entry.unlink(missing_ok=True)
            continue
        if payload.get("process_started") and current["process_started"] != payload["process_started"]:
            log.error(
                "service=drama-supervisor event=media_cleanup_skipped pid=%s reason=pid_reused path=%s",
                media_pid, entry,
            )
            entry.unlink(missing_ok=True)
            continue
        try:
            if os.name == "posix":
                os.killpg(pgid, signal.SIGTERM)
            else:
                os.kill(media_pid, signal.SIGTERM)
            deadline = time.monotonic() + _positive_float(
                termination_grace_sec, DEFAULT_TERMINATION_GRACE_SEC
            )
            while time.monotonic() < deadline:
                try:
                    os.kill(media_pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.05)
            else:
                if os.name == "posix":
                    os.killpg(pgid, signal.SIGKILL)
                else:
                    os.kill(media_pid, signal.SIGKILL)
                kill_deadline = time.monotonic() + 2
                while time.monotonic() < kill_deadline:
                    try:
                        os.kill(media_pid, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(0.05)
            cleaned.append(media_pid)
            log.warning(
                "service=drama-supervisor event=orphan_media_reaped owner_pid=%s pid=%s pgid=%s "
                "job_id=%s project_id=%s operation=%s termination_reason=worker_exit",
                registered_owner, media_pid, pgid, payload.get("job_id", "-"),
                payload.get("project_id", "-"), payload.get("operation", "-"),
            )
        except ProcessLookupError:
            pass
        finally:
            entry.unlink(missing_ok=True)
    return cleaned


def _concurrency_limit() -> int:
    try:
        return max(1, int(os.getenv("MAX_CONCURRENT_FFMPEG", "2")))
    except ValueError:
        return 2


_FFMPEG_SLOTS = threading.BoundedSemaphore(_concurrency_limit())
