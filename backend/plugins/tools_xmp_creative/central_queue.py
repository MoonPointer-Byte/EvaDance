"""Central XMP manual-sync queue over EVA's EXISTING shared MySQL.

Colleague EVA authenticates locally through the existing EVA account/session,
then writes *only a request* to the shared DB. No colleague gets XMP API
execution rights, no browser cookies cross hosts, and no standalone Broker.
The approved Mac mini's existing EVA backend polls/claims jobs and uses its
existing XMP crawler/legacy-owner lock to perform all actual work.

Schema is created ONLY on the approved central owner during a controlled
deployment; colleagues never run migrations. The queue worker is disabled by
default until the Mac mini deployment is explicitly enabled.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from datetime import date
from typing import Any

from fastapi import HTTPException

from backend.db import db_conn

log = logging.getLogger(__name__)

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS xc_sync_requests (
  request_id VARCHAR(36) NOT NULL PRIMARY KEY,
  requested_by BIGINT NOT NULL,
  fingerprint CHAR(64) NOT NULL,
  active_fingerprint CHAR(64) NULL,
  payload_json TEXT NOT NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'queued',
  result_job_id VARCHAR(36) NULL,
  error_summary TEXT NULL,
  created_at DATETIME NOT NULL,
  claimed_at DATETIME NULL,
  finished_at DATETIME NULL,
  UNIQUE KEY xc_unique_active_request (active_fingerprint),
  KEY xc_queue_status_created (status, created_at),
  KEY xc_queue_user_created (requested_by, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

def _payload(raw: dict) -> dict[str, Any]:
    raw = raw or {}
    start, end = raw.get("start_date"), raw.get("end_date")
    if bool(start) != bool(end):
        raise HTTPException(422, "同步开始和结束日期必须同时填写")
    if start:
        try:
            a, z = date.fromisoformat(start), date.fromisoformat(end)
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, "日期格式必须为 YYYY-MM-DD") from exc
        if a > z or (z - a).days > 30:
            raise HTTPException(422, "手动同步日期范围须为 1 至 31 天")
        # Avoid silently scheduling future XMP dates.
        if z > date.today():
            raise HTTPException(422, "结束日期不能晚于今天")
    folders = raw.get("folder_ids") or []
    if not isinstance(folders, list) or len(folders) > 50:
        raise HTTPException(422, "一次最多选择 50 个文件夹")
    try:
        fids = sorted({int(v) for v in folders})
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "folder_id 必须为正整数") from exc
    if any(x <= 0 for x in fids):
        raise HTTPException(422, "folder_id 必须为正整数")
    if not start and not fids:
        raise HTTPException(422, "请填写日期或选择文件夹")
    try:
        folder_type = int(raw.get("folder_type") or 2)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "文件夹类型无效") from exc
    if folder_type not in (1, 2):
        raise HTTPException(422, "文件夹类型必须是 1 或 2")
    return {
        "start_date": str(start) if start else None,
        "end_date": str(end) if end else None,
        "folder_type": folder_type,
        "folder_ids": fids,
    }


def _verified_user(user: dict | None) -> int:
    from .materials import check_user
    check_user(user)
    if user.get("auth_source") == "local_dev":
        raise HTTPException(403, "本地开发账号不能向中央库提交同步任务")
    try:
        user_id = int(user["id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(403, "请使用正式 EVA 账号提交同步任务") from exc
    if user_id <= 0:
        raise HTTPException(403, "请使用正式 EVA 账号提交同步任务")
    return user_id


def ensure_queue_table() -> None:
    """Only the approved Mac mini may provision the shared queue table."""
    from .broker_policy import mode, require_owner
    if mode() != "legacy":
        raise RuntimeError("中央队列迁移只允许唯一的 Mac mini EVA 后端执行")
    require_owner()
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute(CREATE_TABLE)


def submit(user: dict, raw: dict) -> dict:
    return _enqueue(_verified_user(user), _payload(raw))


def enqueue_scheduled(raw: dict) -> dict:
    """07:00 jobs enter the SAME queue, so manual and scheduled cannot collide."""
    from .broker_policy import mode, require_owner
    if mode() != "legacy" or os.getenv("EVA_XMP_CENTRAL_QUEUE_WORKER") != "1":
        raise RuntimeError("定时队列只允许中央 Mac mini Worker")
    require_owner()
    return _enqueue(0, _payload(raw))


def _enqueue(user_id: int, data: dict) -> dict:
    key = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    new_id = str(uuid.uuid4())
    try:
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO xc_sync_requests
                   (request_id, requested_by, fingerprint, active_fingerprint,
                    payload_json, status, created_at)
                   VALUES (%s,%s,%s,%s,%s,'queued',NOW())""",
                (new_id, user_id, key, key, json.dumps(data, sort_keys=True)),
            )
            return {"ok": True, "job_id": new_id, "status": "queued",
                    "central_sync": True, "deduplicated": False,
                    "message": "中央任务已排队，Mac mini 将在空闲时执行"}
    except Exception as exc:
        # Same-scope requests share one active row. A DB outage must NOT
        # silently fall back to running XMP on the colleague computer.
        import pymysql
        if isinstance(exc, pymysql.err.IntegrityError) and exc.args and exc.args[0] == 1062:
            with db_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    """SELECT request_id,status FROM xc_sync_requests
                       WHERE active_fingerprint=%s AND status IN ('queued','dispatching','running')
                       LIMIT 1""", (key,),
                )
                existing = cur.fetchone()
            if existing:
                return {"ok": True, "job_id": existing["request_id"],
                        "status": existing["status"], "central_sync": True,
                        "deduplicated": True, "message": "相同范围的中央同步已在排队或运行"}
        if isinstance(exc, pymysql.err.ProgrammingError) and exc.args and exc.args[0] == 1146:
            raise HTTPException(503, "Mac mini 中央任务表尚未升级，未提交同步任务") from exc
        log.exception("central XMP queue submission failed")
        raise HTTPException(503, "中央数据库暂时无法接受同步任务，未在本机执行 XMP 抓取") from exc


def get_request(request_id: str) -> dict | None:
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT q.request_id, q.status AS queue_status, q.created_at,
                      q.finished_at, q.result_job_id, q.error_summary AS queue_error,
                      j.status AS crawler_status, j.item_count,
                      j.error_summary AS crawler_message
               FROM xc_sync_requests q LEFT JOIN xc_jobs j ON BINARY j.job_id=BINARY q.result_job_id
               WHERE q.request_id=%s""",
            (request_id,),
        )
        row = cur.fetchone()
    if not row:
        return None
    result_status = row["crawler_status"]
    status = ("done" if result_status == "done" else "error" if result_status == "error"
              else "running" if row["queue_status"] in ("dispatching", "running")
              else row["queue_status"])
    return {
        "ok": True, "job_id": row["request_id"], "status": status,
        "central_sync": True, "result_job_id": row["result_job_id"],
        "item_count": row["item_count"] or 0,
        "error_summary": row["crawler_message"] if result_status == "error" else row["queue_error"],
        "created_at": row["created_at"], "finished_at": row["finished_at"],
    }


def list_requests(limit: int = 30) -> list[dict]:
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT request_id FROM xc_sync_requests
               ORDER BY created_at DESC LIMIT %s""", (max(1, min(int(limit), 100)),),
        )
        ids = [r["request_id"] for r in cur.fetchall()]
    return [v for ident in ids if (v := get_request(ident)) is not None]


def _finalize_completed() -> None:
    with db_conn() as conn, conn.cursor() as cur:
        # Crash recovery: a crawl with the same deterministic request id may
        # have been inserted before the queue mapping was committed.
        cur.execute(
            """UPDATE xc_sync_requests q
               JOIN xc_jobs j ON BINARY j.job_id=BINARY q.request_id
               SET q.result_job_id=j.job_id,q.status='running'
               WHERE q.status='dispatching' AND q.result_job_id IS NULL"""
        )
        cur.execute(
            """UPDATE xc_sync_requests q
               JOIN xc_jobs j ON BINARY j.job_id=BINARY q.result_job_id
               SET q.status=IF(j.status='done','done','error'),
                   q.error_summary=IF(j.status='done',NULL,LEFT(j.error_summary,1000)),
                   q.active_fingerprint=NULL,q.finished_at=NOW()
               WHERE q.status='running' AND j.status IN ('done','error')"""
        )
        # A claim abandoned BEFORE any crawler row was inserted can safely
        # return to the queue. Do not reset claims if a crawler row exists.
        cur.execute(
            """UPDATE xc_sync_requests q
               LEFT JOIN xc_jobs j ON BINARY j.job_id=BINARY q.request_id
               SET q.status='queued',q.claimed_at=NULL
               WHERE q.status='dispatching' AND q.result_job_id IS NULL
                 AND j.job_id IS NULL
                 AND q.claimed_at < NOW() - INTERVAL 2 MINUTE"""
        )


def _busy_crawler() -> bool:
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM xc_jobs WHERE status='running'")
        return bool(cur.fetchone()["n"])


def dispatch_next() -> None:
    """Owner-only scheduler callback; never invoked by a colleague client."""
    if os.getenv("EVA_XMP_CENTRAL_QUEUE_WORKER") != "1":
        return
    from .broker_policy import mode, require_owner
    if mode() != "legacy":
        return
    require_owner()
    _finalize_completed()
    if _busy_crawler():
        return
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT request_id,payload_json FROM xc_sync_requests
               WHERE status='queued'
               ORDER BY (requested_by=0) DESC,created_at,request_id LIMIT 1 FOR UPDATE"""
        )
        row = cur.fetchone()
        if not row:
            return
        cur.execute(
            """UPDATE xc_sync_requests SET status='dispatching',claimed_at=NOW()
               WHERE request_id=%s AND status='queued'""", (row["request_id"],),
        )
        if cur.rowcount != 1:
            return
    request_id = row["request_id"]
    try:
        payload = json.loads(row["payload_json"])
        from .service import crawl_videos
        result = crawl_videos(
            start_date=payload.get("start_date"), end_date=payload.get("end_date"),
            folder_type=payload["folder_type"], folder_ids=payload.get("folder_ids"),
            background=True, job_id=request_id,
        )
        actual_id = result["job_id"]
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """UPDATE xc_sync_requests SET status='running',result_job_id=%s
                   WHERE request_id=%s AND status='dispatching'""",
                (actual_id, request_id),
            )
        log.info("xmp central queue dispatched request=%s crawl=%s", request_id, actual_id)
    except Exception as exc:
        message = str(exc)
        # A crawler may have started successfully before the queue mapping
        # failed. Reconcile by the deterministic job ID FIRST; never report
        # an error that would allow a duplicate paid/limited API operation.
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT status FROM xc_jobs WHERE job_id=%s", (request_id,))
            existing_crawl = cur.fetchone()
            if existing_crawl:
                cur.execute(
                    """UPDATE xc_sync_requests SET status='running',result_job_id=%s
                       WHERE request_id=%s AND status='dispatching'""",
                    (request_id, request_id),
                )
                log.warning("xmp dispatch mapping recovered request=%s", request_id)
                return
            lock_busy = any(phrase in message for phrase in
                            ("已有 XMP 同步", "已有XMP同步", "拒绝重复抓取"))
            if lock_busy:
                cur.execute(
                    """UPDATE xc_sync_requests SET status='queued',claimed_at=NULL
                       WHERE request_id=%s AND status='dispatching'""", (request_id,),
                )
            else:
                cur.execute(
                    """UPDATE xc_sync_requests SET status='error',error_summary=%s,
                       active_fingerprint=NULL,finished_at=NOW()
                       WHERE request_id=%s AND status='dispatching'""",
                    (message[:500], request_id),
                )
        if not lock_busy:
            log.exception("xmp central queue dispatch failed request=%s", request_id)


def register_owner_poller() -> None:
    if os.getenv("EVA_XMP_CENTRAL_QUEUE_WORKER") != "1":
        return
    from .broker_policy import mode, require_owner
    if mode() != "legacy":
        return
    require_owner()
    ensure_queue_table()
    from backend.services.job_scheduler import ensure_scheduler_started, get_scheduler
    ensure_scheduler_started()
    get_scheduler().add_job(
        dispatch_next, trigger="interval", seconds=8,
        id="xc_central_manual_queue", replace_existing=True,
        coalesce=True, max_instances=1,
    )
    log.info("Mac mini central XMP queue worker registered")
