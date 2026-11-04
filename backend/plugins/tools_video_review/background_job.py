"""Detached backend-owned review job, independent of the browser and HTTP worker.

Only a validated local artifact path and a server-generated job id are accepted.
No browser, extension or frontend connection is required after submission.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1 or not re.fullmatch(r"[0-9a-f]{16}", argv[0]):
        raise SystemExit("Invalid server review job id")
    job_id = argv[0]
    from backend.bootstrap import bootstrap_environment

    bootstrap_environment()
    from backend.plugins.tools_video_review import service

    artifact = service.jobs_root() / job_id
    payload_path = artifact / "payload.private.json"
    if not artifact.is_dir() or not payload_path.is_file():
        raise SystemExit("Review job payload missing")
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not payload.get("inputs"):
        raise SystemExit("Invalid persisted review job payload")
    (artifact / "sidecar.pid").write_text(str(os.getpid()), encoding="ascii")
    # The runner uses the same engine, report archival, DB lifecycle and
    # cancellation semantics as the original in-process background thread.
    import threading
    import time

    with service._job_lock:
        service._jobs[job_id] = {
            "proc": None,
            "thread": None,
            "cancel_event": threading.Event(),
            "deadline_monotonic": time.monotonic() + service.video_review_execution_timeout_sec(),
            "logs": [],
            "project_id": payload.get("project_id") or payload.get("drama_project_id"),
        }
    try:
        service._run_job_thread(job_id, payload, artifact)
    finally:
        # Private request data may contain short-lived CDN authentication headers.
        # Never keep it in the final archive or logs.
        payload_path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
