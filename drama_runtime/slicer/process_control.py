from __future__ import annotations

import os
import subprocess
import threading
from slicer.execution_guard import child_guard_options


def _concurrency_limit() -> int:
    try:
        return max(1, int(os.getenv("MAX_CONCURRENT_FFMPEG", "2")))
    except ValueError:
        return 2


_FFMPEG_SLOTS = threading.BoundedSemaphore(_concurrency_limit())


def run_ffmpeg(command: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a media command with bounded concurrency and isolated interrupts."""
    with _FFMPEG_SLOTS:
        proc = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
            start_new_session=(os.name == "posix"),
            **child_guard_options(),
        )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-4000:]
        raise RuntimeError(
            f"FFmpeg failed with exit code {proc.returncode}: {detail or 'no diagnostic output'}"
        )
    return proc
