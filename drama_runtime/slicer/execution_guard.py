"""POSIX guards are kept on stable inodes, including in media child processes."""
import fcntl
import os
from contextvars import ContextVar
from pathlib import Path

execution_fds = ContextVar("execution_fds", default=())


def acquire_guard(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def child_guard_options():
    return {"pass_fds": execution_fds.get()} if execution_fds.get() else {}
