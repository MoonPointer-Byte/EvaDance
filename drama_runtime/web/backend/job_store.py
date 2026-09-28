"""Local durable queue. All scheduling decisions are short SQLite transactions."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
import subprocess
import re
from contextlib import contextmanager
from pathlib import Path

ACTIVE = ("queued", "running", "retry_wait", "interrupted")
TERMINAL = ("completed", "failed", "cancelled")


class ProgressOwnershipError(RuntimeError):
    """Raised when two producers try to own one attempt's business progress."""


class ProgressRegressionError(RuntimeError):
    """Raised when business progress moves backwards within one attempt."""


class JobStore:
    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if str(self.path).startswith("/Volumes/"):
            mounts = subprocess.check_output(["/sbin/mount"], text=True)
            for line in mounts.splitlines():
                match = re.search(r" on (.+) \((smbfs|nfs|afpfs|webdav)[,)]", line)
                if match and self.path.is_relative_to(Path(match[1])):
                    raise ValueError("Task SQLite database must be on local storage, not a network share")
        self.migrate()

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA synchronous=FULL")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self):
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def migrate(self):
        with self.connection() as conn:
            if (conn.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone()
                    and not conn.execute("SELECT 1 FROM sqlite_master WHERE name='task_schema_versions'").fetchone()):
                backup = self.path.with_name(f"{self.path.name}.pre-tasks-{uuid.uuid4().hex[:8]}.bak")
                with sqlite3.connect(backup) as destination:
                    conn.backup(destination)
            conn.execute("PRAGMA journal_mode=WAL")
        with self.transaction() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS task_schema_versions(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)")
            version = conn.execute("SELECT max(version) FROM task_schema_versions").fetchone()[0]
            if version and version > 4:
                raise RuntimeError("Task database schema is newer than this application")
            if conn.execute("SELECT 1 FROM task_schema_versions WHERE version=1").fetchone():
                self._migration_two(conn)
                self._migration_three(conn)
                self._migration_four(conn)
                return
            statements = [
                """CREATE TABLE jobs(id TEXT PRIMARY KEY, job_type TEXT NOT NULL, project_id TEXT,
                created_by TEXT, status TEXT NOT NULL, priority INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL, queued_at REAL NOT NULL, started_at REAL, finished_at REAL,
                payload TEXT NOT NULL, cancel_requested INTEGER NOT NULL DEFAULT 0)""",
                """CREATE TABLE job_items(id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
                project_id TEXT NOT NULL, position INTEGER NOT NULL, status TEXT NOT NULL,
                step TEXT NOT NULL DEFAULT '', progress INTEGER NOT NULL DEFAULT 0,
                payload TEXT NOT NULL, result TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL, started_at REAL, finished_at REAL, heartbeat_at REAL,
                available_at REAL NOT NULL, retry_count INTEGER NOT NULL DEFAULT 0,
                max_retries INTEGER NOT NULL DEFAULT 3, attempt INTEGER NOT NULL DEFAULT 0,
                worker_id TEXT, token TEXT, error_code TEXT, error_message TEXT,
                UNIQUE(job_id, position))""",
                """CREATE TABLE project_leases(project_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL REFERENCES jobs(id), item_id TEXT NOT NULL UNIQUE REFERENCES job_items(id),
                worker_id TEXT NOT NULL, token TEXT NOT NULL UNIQUE, acquired_at REAL NOT NULL,
                heartbeat_at REAL NOT NULL, expires_at REAL NOT NULL)""",
                """CREATE TABLE job_events(id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL REFERENCES jobs(id), item_id TEXT, status TEXT NOT NULL,
                message TEXT NOT NULL, created_at REAL NOT NULL)""",
                "CREATE INDEX items_queue ON job_items(status, available_at, created_at)",
                "CREATE INDEX items_project ON job_items(project_id, status)",
                "CREATE INDEX events_job ON job_events(job_id, id)",
                "CREATE INDEX leases_expiry ON project_leases(expires_at)",
            ]
            for statement in statements:
                conn.execute(statement)
            conn.execute("INSERT INTO task_schema_versions VALUES(1, ?)", (time.time(),))
            self._migration_two(conn)
            self._migration_three(conn)
            self._migration_four(conn)

    @staticmethod
    def _migration_two(conn):
        if conn.execute("SELECT 1 FROM task_schema_versions WHERE version=2").fetchone():
            return
        conn.execute("ALTER TABLE job_items ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")
        conn.execute("CREATE TABLE batch_reservations(drama_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, job_id TEXT NOT NULL REFERENCES jobs(id))")
        conn.execute("INSERT INTO task_schema_versions VALUES(2, ?)", (time.time(),))

    @staticmethod
    def _migration_three(conn):
        if conn.execute("SELECT 1 FROM task_schema_versions WHERE version=3").fetchone():
            return
        columns = {row[1] for row in conn.execute("PRAGMA table_info(job_items)")}
        if "stage_progress" not in columns:
            conn.execute("ALTER TABLE job_items ADD COLUMN stage_progress INTEGER NOT NULL DEFAULT 0")
        if "progress_owner" not in columns:
            conn.execute("ALTER TABLE job_items ADD COLUMN progress_owner TEXT NOT NULL DEFAULT ''")
        if "progress_attempt" not in columns:
            conn.execute("ALTER TABLE job_items ADD COLUMN progress_attempt INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            "UPDATE job_items SET stage_progress=progress, progress_attempt=attempt, "
            "progress_owner=CASE WHEN progress > 0 THEN 'legacy' ELSE progress_owner END"
        )
        conn.execute("INSERT INTO task_schema_versions VALUES(3, ?)", (time.time(),))

    @staticmethod
    def _migration_four(conn):
        if conn.execute("SELECT 1 FROM task_schema_versions WHERE version=4").fetchone():
            return
        columns = {row[1] for row in conn.execute("PRAGMA table_info(job_items)")}
        if "progress_message" not in columns:
            conn.execute("ALTER TABLE job_items ADD COLUMN progress_message TEXT NOT NULL DEFAULT ''")
        conn.execute("INSERT INTO task_schema_versions VALUES(4, ?)", (time.time(),))

    @staticmethod
    def _event(conn, job_id, item_id, status, message=""):
        conn.execute("INSERT INTO job_events(job_id,item_id,status,message,created_at) VALUES(?,?,?,?,?)",
                     (job_id, item_id, status, message, time.time()))

    def submit(self, job_type, items, *, created_by=None, payload=None, job_id=None):
        job_id = job_id or uuid.uuid4().hex
        now = time.time()
        if not items:
            raise ValueError("No work items")
        with self.transaction() as conn:
            conn.execute("INSERT INTO jobs(id,job_type,project_id,created_by,status,created_at,queued_at,payload) VALUES(?,?,?,?,?,?,?,?)",
                         (job_id, job_type, items[0]["project_id"] if len(items) == 1 else None,
                          created_by, "queued", now, now, json.dumps(payload or {})))
            for position, item in enumerate(items):
                if job_type == "batch_import":
                    try:
                        conn.execute("INSERT INTO batch_reservations VALUES(?,?,?)", (str(item["drama_id"]), item["project_id"], job_id))
                    except sqlite3.IntegrityError:
                        raise ValueError(f"Drama {item['drama_id']} already has a batch job; retry the existing item") from None
                item_id = uuid.uuid4().hex
                conn.execute("INSERT INTO job_items(id,job_id,project_id,position,status,payload,created_at,available_at) VALUES(?,?,?,?,?,?,?,?)",
                             (item_id, job_id, item["project_id"], position, "queued", json.dumps(item), now, now))
                self._event(conn, job_id, item_id, "queued")
        return self.get(job_id)

    @staticmethod
    def _decode(row):
        result = dict(row)
        for name in ("payload", "result"):
            if name in result:
                result[name] = json.loads(result[name])
        return result

    def get(self, job_id):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise FileNotFoundError(job_id)
            job = self._decode(row)
            job["items"] = [self._decode(r) for r in conn.execute("SELECT * FROM job_items WHERE job_id=? ORDER BY position", (job_id,))]
            return job

    def list(self, project_id=None, *, limit=100):
        with self.connection() as conn:
            rows = conn.execute("SELECT DISTINCT j.id FROM jobs j JOIN job_items i ON i.job_id=j.id WHERE (? IS NULL OR i.project_id=?) ORDER BY j.created_at DESC LIMIT ?", (project_id, project_id, limit)).fetchall()
        return [self.get(row[0]) for row in rows]

    def running(self, worker_id):
        with self.connection() as conn:
            return [self._decode(r) for r in conn.execute("SELECT i.*, j.cancel_requested AS job_cancel_requested FROM job_items i JOIN jobs j ON j.id=i.job_id WHERE i.status='running' AND i.worker_id=?", (worker_id,))]

    def counts(self):
        with self.connection() as conn:
            return {row[0]: row[1] for row in conn.execute("SELECT status,count(*) FROM job_items GROUP BY status")}

    def is_cancelled(self, item):
        with self.connection() as conn:
            row = conn.execute("SELECT i.cancel_requested OR j.cancel_requested FROM job_items i JOIN jobs j ON j.id=i.job_id WHERE i.id=?", (item["id"],)).fetchone()
            return bool(row and row[0])

    @staticmethod
    def _aggregate(conn, job_id):
        states = [r[0] for r in conn.execute("SELECT status FROM job_items WHERE job_id=?", (job_id,))]
        status = next((s for s in ("running", "queued", "retry_wait", "interrupted") if s in states), None)
        if status is None:
            status = "failed" if "failed" in states else "cancelled" if "cancelled" in states else "completed"
        conn.execute("UPDATE jobs SET status=?, finished_at=? WHERE id=?",
                     (status, time.time() if status in TERMINAL else None, job_id))

    def claim(self, worker_id, *, ttl=120, now=None):
        now = time.time() if now is None else now
        with self.transaction() as conn:
            for row in conn.execute("SELECT id,job_id FROM job_items WHERE status IN ('retry_wait','interrupted') AND available_at<=?", (now,)).fetchall():
                conn.execute("UPDATE job_items SET status='queued' WHERE id=?", (row["id"],))
                self._event(conn, row["job_id"], row["id"], "queued", "Retry/resume ready")
                self._aggregate(conn, row["job_id"])
            if conn.execute("SELECT count(*) FROM job_items WHERE status='running'").fetchone()[0] >= 2:
                return None
            row = conn.execute("""SELECT i.*,j.job_type FROM job_items i JOIN jobs j ON j.id=i.job_id
                WHERE i.status='queued' AND j.cancel_requested=0 AND i.cancel_requested=0 AND i.available_at<=?
                AND NOT EXISTS(SELECT 1 FROM project_leases l WHERE l.project_id=i.project_id)
                ORDER BY j.priority DESC,i.created_at,i.position LIMIT 1""", (now,)).fetchone()
            if not row:
                return None
            token = uuid.uuid4().hex
            conn.execute("INSERT INTO project_leases VALUES(?,?,?,?,?,?,?,?)",
                         (row["project_id"], row["job_id"], row["id"], worker_id, token, now, now, now + ttl))
            conn.execute("UPDATE job_items SET status='running',worker_id=?,token=?,started_at=?,heartbeat_at=?,attempt=attempt+1 WHERE id=?",
                         (worker_id, token, now, now, row["id"]))
            conn.execute("UPDATE jobs SET status='running',started_at=coalesce(started_at,?) WHERE id=?", (now, row["job_id"]))
            self._event(conn, row["job_id"], row["id"], "running")
            item = self._decode(row)
            item.update(token=token, worker_id=worker_id, status="running", attempt=row["attempt"] + 1)
            return item

    def heartbeat(self, worker_id, *, ttl=120):
        now = time.time()
        with self.transaction() as conn:
            conn.execute("UPDATE project_leases SET heartbeat_at=?,expires_at=? WHERE worker_id=?", (now, now + ttl, worker_id))
            conn.execute("UPDATE job_items SET heartbeat_at=? WHERE worker_id=? AND status='running'", (now, worker_id))

    def update_business_progress(
        self,
        item,
        *,
        owner,
        stage,
        stage_progress,
        overall_progress,
        message=None,
        result=None,
    ):
        stage_progress = int(stage_progress)
        overall_progress = int(overall_progress)
        if not owner:
            raise ValueError("Business progress owner is required")
        if not 0 <= stage_progress <= 100 or not 0 <= overall_progress <= 100:
            raise ValueError("Progress must be between 0 and 100")
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT progress,progress_owner,progress_attempt,attempt FROM job_items "
                "WHERE id=? AND token=? AND status='running'",
                (item["id"], item["token"]),
            ).fetchone()
            if not row:
                return False
            attempt = int(row["attempt"])
            same_attempt = int(row["progress_attempt"] or 0) == attempt
            current_owner = str(row["progress_owner"] or "")
            if same_attempt and current_owner and current_owner != owner:
                raise ProgressOwnershipError(
                    f"Progress is owned by {current_owner}; {owner} cannot write attempt {attempt}"
                )
            if same_attempt and overall_progress < int(row["progress"] or 0):
                raise ProgressRegressionError(
                    f"Overall progress cannot regress from {row['progress']} to {overall_progress} "
                    f"within attempt {attempt}"
                )
            conn.execute(
                "UPDATE job_items SET step=?,stage_progress=?,progress=?,progress_owner=?,"
                "progress_attempt=?,progress_message=coalesce(?,progress_message),"
                "result=coalesce(?,result) WHERE id=? AND token=? AND status='running'",
                (
                    stage,
                    stage_progress,
                    overall_progress,
                    owner,
                    attempt,
                    message,
                    json.dumps(result) if result is not None else None,
                    item["id"],
                    item["token"],
                ),
            )
            return True

    def progress(self, item, step, progress, result=None):
        """Compatibility wrapper for callers not yet supplying separate stage progress."""
        return self.update_business_progress(
            item,
            owner=str(item.get("job_type") or item.get("payload", {}).get("stage") or "job"),
            stage=step,
            stage_progress=progress,
            overall_progress=progress,
            result=result,
        )

    def finish(self, item, status, *, result=None, error=None, retryable=False):
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM job_items WHERE id=? AND token=? AND status='running'", (item["id"], item["token"])).fetchone()
            if not row:
                return False
            retry_count = row["retry_count"]
            available = time.time()
            cancelled = row["cancel_requested"] or conn.execute("SELECT cancel_requested FROM jobs WHERE id=?", (item["job_id"],)).fetchone()[0]
            if cancelled:
                status, retryable = "cancelled", False
            if retryable and retry_count < row["max_retries"]:
                status = "retry_wait"
                available += (10, 30, 90)[min(retry_count, 2)]
                retry_count += 1
            conn.execute("""UPDATE job_items SET status=?,result=?,error_code=?,error_message=?,
                retry_count=?,available_at=?,finished_at=?,
                progress=CASE WHEN ?='completed' THEN 100 ELSE progress END,
                stage_progress=CASE WHEN ?='completed' THEN 100 ELSE stage_progress END,
                progress_attempt=CASE WHEN ?='completed' THEN attempt ELSE progress_attempt END
                WHERE id=? AND token=?""",
                         (status, json.dumps(result or {}), type(error).__name__ if error else None,
                          str(error) if error else None, retry_count, available,
                          time.time() if status in TERMINAL else None, status, status, status,
                          item["id"], item["token"]))
            conn.execute("DELETE FROM project_leases WHERE item_id=? AND token=?", (item["id"], item["token"]))
            self._event(conn, item["job_id"], item["id"], status, str(error or ""))
            self._aggregate(conn, item["job_id"])
            return True

    def recover(self, can_recover, *, now=None):
        """Caller must hold a live-process exclusion guard while checking/repairing."""
        now = time.time() if now is None else now
        recovered = []
        with self.transaction() as conn:
            rows = conn.execute("SELECT i.* FROM job_items i JOIN project_leases l ON l.item_id=i.id WHERE i.status='running' AND l.expires_at<=?", (now,)).fetchall()
            for row in rows:
                item = self._decode(row)
                if not can_recover(item):
                    continue
                self._event(conn, row["job_id"], row["id"], "interrupted", "Worker lease expired")
                cancelled = row["cancel_requested"] or conn.execute("SELECT cancel_requested FROM jobs WHERE id=?", (row["job_id"],)).fetchone()[0]
                status = "cancelled" if cancelled else "interrupted" if row["retry_count"] < row["max_retries"] else "failed"
                conn.execute("UPDATE job_items SET status=?,token=NULL,worker_id=NULL,retry_count=retry_count+1,available_at=?,error_code='WorkerInterrupted',error_message='Worker lease expired',finished_at=? WHERE id=?",
                             (status, now, now if status in TERMINAL else None, row["id"]))
                conn.execute("DELETE FROM project_leases WHERE item_id=?", (row["id"],))
                self._aggregate(conn, row["job_id"])
                recovered.append(item)
        return recovered

    def cancel(self, job_id):
        self.get(job_id)
        with self.transaction() as conn:
            conn.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job_id,))
            conn.execute("UPDATE job_items SET status='cancelled',finished_at=? WHERE job_id=? AND status IN ('queued','retry_wait','interrupted')", (time.time(), job_id))
            self._event(conn, job_id, None, "cancel_requested")
            self._aggregate(conn, job_id)
        return self.get(job_id)

    def cancel_item(self, job_id, item_id):
        self.get(job_id)
        with self.transaction() as conn:
            conn.execute("UPDATE job_items SET cancel_requested=1,finished_at=CASE WHEN status IN ('queued','retry_wait','interrupted') THEN ? ELSE finished_at END,status=CASE WHEN status IN ('queued','retry_wait','interrupted') THEN 'cancelled' ELSE status END WHERE job_id=? AND id=?", (time.time(), job_id, item_id))
            self._event(conn, job_id, item_id, "cancel_requested")
            self._aggregate(conn, job_id)
        return self.get(job_id)

    def retry(self, job_id, item_id=None):
        self.get(job_id)
        with self.transaction() as conn:
            cursor = conn.execute("UPDATE job_items SET status='queued',cancel_requested=0,retry_count=0,available_at=?,finished_at=NULL WHERE job_id=? AND (? IS NULL OR id=?) AND status IN ('failed','cancelled')", (time.time(), job_id, item_id, item_id))
            if not cursor.rowcount:
                raise ValueError("No failed or cancelled item to retry")
            conn.execute("UPDATE jobs SET cancel_requested=0 WHERE id=?", (job_id,))
            self._event(conn, job_id, item_id, "queued", "Manual retry")
            self._aggregate(conn, job_id)
        return self.get(job_id)
