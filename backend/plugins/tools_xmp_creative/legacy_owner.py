"""Temporary, explicitly enabled single-Mac-mini XMP sync compatibility.

This mode keeps the existing single-host 07:00 contract while the Broker
migration is deferred. It MUST NOT be used by colleagues or multi-worker
deployments; no database fencing claims are made.
"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
import socket
from pathlib import Path

from fastapi import HTTPException

from backend.db import mysql_settings


def require_legacy_owner() -> None:
    from .broker_policy import data_root
    if os.getenv("EVA_XMP_LEGACY_SINGLE_OWNER") != "1":
        raise HTTPException(503, "兼容同步未获批准，禁止抓取公司 XMP 数据")
    expected = os.getenv("XMP_LEGACY_OWNER_HOST", "").strip().lower().rstrip(".")
    if not expected or expected != socket.gethostname().lower().rstrip("."):
        raise HTTPException(503, "当前不是批准的唯一旧版 XMP 同步主机")
    config = mysql_settings()
    port = int(config["port"])
    is_production_local_db = port == 3306
    # Dedicated isolated rehearsal uses a non-production port and a fresh DB
    # with no external credentials. This exception is never allowed in production.
    is_explicit_test_db = (
        os.getenv("EVA_ENV", "").lower() == "development"
        and os.getenv("EVA_XMP_TEST_MYSQL_PORT", "").strip() == str(port)
        and port not in (3306, 33060)
    )
    if (config["host"] not in ("127.0.0.1", "localhost", "::1")
            or not (is_production_local_db or is_explicit_test_db)):
        raise HTTPException(503, "兼容模式只允许经批准的本机 MySQL，不可用于同事客户端")
    root = data_root()
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise HTTPException(503, "兼容同步数据目录缺失或不安全")


class LegacyLease:
    token = "legacy-local-lock"

    def __init__(self, fd: int):
        self.fd = fd
        self.closed = False

    @contextmanager
    def scope(self):
        from .sync_lease import CURRENT
        mark = CURRENT.set(self)
        try:
            yield self
        finally:
            CURRENT.reset(mark)

    def assert_valid(self):
        if self.closed:
            raise RuntimeError("XMP 旧版兼容锁已释放")
        require_legacy_owner()

    def execute(self, sql, args=()):
        self.assert_valid()
        from backend.db import execute
        return execute(sql, args)

    def publish(self, callback):
        self.assert_valid()
        return callback()

    def watermark(self, scope: str):
        self.assert_valid()
        from .broker_policy import data_root
        path = data_root() / ("last-complete-" + scope + ".json")
        if not path.is_file() or path.is_symlink():
            return None
        try:
            from datetime import date
            result = json.loads(path.read_text(encoding="utf-8")).get("updated_through")
            return date.fromisoformat(result) if result else None
        except (OSError, ValueError, TypeError):
            return None

    def complete(self, job_sql, args, scope, through=None,
                 prepare=lambda: None, db_prepare=None):
        self.assert_valid()
        from backend.db import db_conn
        with db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(job_sql, args)
                if cur.rowcount != 1:
                    raise RuntimeError("XMP 任务完成更新没有精确匹配一条记录")
                if db_prepare is not None:
                    # Catalog rows and DONE state are committed atomically.
                    db_prepare(cur)
                prepare()
            conn.commit()

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
        finally:
            os.close(self.fd)


class LegacyController:
    def acquire(self, node, host, *, ttl=120, heartbeat=True):
        from .broker_policy import data_root
        require_legacy_owner()
        if host.lower().rstrip(".") != socket.gethostname().lower().rstrip("."):
            raise RuntimeError("XMP 兼容模式的实际主机与预期不符")
        lock = data_root() / ".legacy-single-owner.lock"
        fd = os.open(lock, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(fd)
            raise RuntimeError("已有 XMP 同步正在进行；拒绝重复抓取") from exc
        return LegacyLease(fd)
