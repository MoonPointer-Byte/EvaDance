"""Server-owned durable video-review submissions.

The browser submits a complete manifest once. Only the server dispatches small
review jobs. Never automatically replay an ambiguous dispatch or a paid failure.
Disabled by default until explicitly enabled on a single chosen server.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
import os
import threading
import time
import uuid
from typing import Any
from urllib.parse import urlsplit

from backend.db import db_conn
from backend.plugins.tools_video_review import service

log = logging.getLogger(__name__)
_thread: threading.Thread | None = None
_stop = threading.Event()
_wake = threading.Event()
_lock = threading.Lock()
_schema_lock=threading.Lock()
_schema_ready=False
BATCH_SIZE = 40
MAX_INPUTS = 10000
FINAL = ("success", "partial", "failed", "cancelled", "canceled", "stopped", "timeout")


def enabled() -> bool:
    """Only the central server may consume and dispatch paid review jobs."""
    return os.getenv("EVA_REVIEW_BATCH_DISPATCHER", "0").lower() in ("1", "true", "on")


def remote_submission_enabled() -> bool:
    """A colleague can enqueue into shared MySQL; never execute local workers."""
    return os.getenv("EVA_REVIEW_BATCH_REMOTE_SUBMIT", "0").lower() in ("1", "true", "on")


def accepts_submissions() -> bool:
    return enabled() or remote_submission_enabled()


def ensure_tables() -> None:
    global _schema_ready
    if not enabled():
        # Colleague clients must never create/alter shared production tables.
        # Table was provisioned once by the approved central Mac mini.
        return
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        _create_tables()
        _schema_ready=True


def _create_tables() -> None:
    with db_conn() as c, c.cursor() as cur:
        cur.execute("""
        CREATE TABLE IF NOT EXISTS vr_batch_requests (
          batch_id CHAR(32) PRIMARY KEY,
          owner_user_id BIGINT UNSIGNED NOT NULL,
          client_key VARCHAR(100) NOT NULL,
          manifest_digest CHAR(64) NOT NULL,
          review_version VARCHAR(80) NOT NULL,
          options_json TEXT NOT NULL,
          total_items INT NOT NULL,
          status VARCHAR(24) NOT NULL DEFAULT 'queued',
          created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
          finished_at DATETIME(6) NULL,
          UNIQUE KEY uq_review_batch_owner_key (owner_user_id,client_key),
          KEY idx_review_batch_owner_created (owner_user_id,created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS vr_batch_parts (
          batch_id CHAR(32) NOT NULL,
          part_index INT UNSIGNED NOT NULL,
          payload_json MEDIUMTEXT NOT NULL,
          status VARCHAR(24) NOT NULL DEFAULT 'queued',
          job_id VARCHAR(64) NULL,
          error_summary VARCHAR(512) NULL,
          updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
          PRIMARY KEY (batch_id,part_index),
          KEY idx_review_part_status (status,batch_id),
          UNIQUE KEY uq_review_batch_job_id (job_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)


def _canonical_manifest(urls: list[str], names: dict[str,str], opts: dict[str,Any],
                        candidates: list[dict[str,Any]] | None = None
                        ) -> tuple[list[str],dict[str,str],str,list[dict[str,str]]]:
    if not urls or len(urls) > MAX_INPUTS:
        raise ValueError("整批审核仅接受 1 至 10000 条视频直链")
    clean = []
    seen = set()
    for raw in urls:
        url = str(raw).strip()
        p = urlsplit(url)
        if p.scheme not in ("https", "http") or not p.hostname or p.username or p.password or len(url)>2048:
            raise ValueError("名称表包含无效或不受支持的视频链接")
        # Do not turn a batch submission into an internal-network scanner.
        if p.hostname.lower() in ("localhost", "localhost.localdomain"):
            raise ValueError("审核直链不能指向内部地址")
        try:
            ip=ipaddress.ip_address(p.hostname)
        except ValueError:
            pass
        else:
            if not ip.is_global:
                raise ValueError("审核直链不能指向内部地址")
        if url not in seen:
            seen.add(url)
            clean.append(url)
    display = {url:str(names[url])[:180] for url in clean if url in names and str(names[url]).strip()}
    candidate_rows = []
    candidate_urls = set()
    candidate_ids = set()
    for entry in candidates or []:
        if not isinstance(entry,dict):
            raise ValueError("中央索引候选信息格式无效")
        lid = str(entry.get("local_id") or "").strip()
        name = str(entry.get("original_filename") or "").strip()
        url = str(entry.get("video_url") or "").strip()
        if not re.fullmatch(r"[1-9][0-9]{0,19}",lid) or not 0<len(name)<=220:
            raise ValueError("中央索引候选Local ID或文件名无效")
        if url not in seen or not url.startswith("https://"):
            raise ValueError("中央索引视频URL不在本次名单中或不是HTTPS")
        if lid in candidate_ids or url in candidate_urls:
            raise ValueError("中央索引候选素材重复，未提交审核")
        candidate_ids.add(lid); candidate_urls.add(url)
        candidate_rows.append({"local_id":lid,"original_filename":name,"video_url":url})
    # A retried batch with the same idempotency key must have EXACTLY the same
    # candidate identities, not merely the same video URLs.
    candidate_rows.sort(key=lambda v:(v["video_url"],v["local_id"]))
    manifest=json.dumps([clean,display,opts,candidate_rows],ensure_ascii=False,
                        sort_keys=True,separators=(",",":")).encode()
    if len(manifest)>5_000_000:
        raise ValueError("整批名单数据超过 5MB，请分表提交")
    digest = hashlib.sha256(manifest).hexdigest()
    return clean,display,digest,candidate_rows


def submit(*, owner_id: int, client_key: str, urls: list[str], names: dict[str,str],
           options: dict[str,Any], candidates: list[dict[str,Any]] | None = None) -> dict[str,Any]:
    if not accepts_submissions():
        raise RuntimeError("本机未配置中央批量任务提交，请升级 EVA 客户端")
    if enabled() and not service._detached_worker_enabled():
        raise RuntimeError("独立审核 Worker 未启用，拒绝创建无法执行的后台队列")
    if not owner_id or not client_key or len(client_key)>100:
        raise ValueError("必须使用已登录的用户和唯一提交标识")
    if not options.get("review_version"):
        raise ValueError("审核规则版本未确认")
    allowed={"mode","lang","blooper","cncheck","stylecheck","contcheck",
             "violcheck","viol_region","soft_continue","review_version","save_to_selected_folder"}
    opts={k:v for k,v in options.items() if k in allowed}
    clean,display,digest,validated_candidates=_canonical_manifest(urls,names,opts,candidates)
    ensure_tables()
    by_url = {c["video_url"]:c for c in validated_candidates}
    batch_id=uuid.uuid4().hex
    with db_conn() as c,c.cursor() as cur:
        # Serialize duplicate keys per owner. A timeout on a submitted request
        # is resolved with the same key, never by creating another paid batch.
        cur.execute("SELECT batch_id,manifest_digest FROM vr_batch_requests WHERE owner_user_id=%s AND client_key=%s FOR UPDATE",
                    (owner_id,client_key))
        prior=cur.fetchone()
        if prior:
            if prior["manifest_digest"] != digest:
                raise ValueError("同一提交标识包含不同素材，请重新确认任务")
            batch_id=prior["batch_id"]
        else:
            cur.execute("""INSERT INTO vr_batch_requests
                (batch_id,owner_user_id,client_key,manifest_digest,review_version,options_json,total_items)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (batch_id,owner_id,client_key,digest,opts["review_version"],json.dumps(opts,ensure_ascii=False),len(clean)))
            for i,start in enumerate(range(0,len(clean),BATCH_SIZE)):
                part=clean[start:start+BATCH_SIZE]
                payload={"urls":part,"url_names":{u:display[u] for u in part if u in display},
                         "catalog_candidates":[by_url[u] for u in part if u in by_url]}
                cur.execute("INSERT INTO vr_batch_parts(batch_id,part_index,payload_json) VALUES (%s,%s,%s)",
                            (batch_id,i,json.dumps(payload,ensure_ascii=False)))
    _wake.set()
    return status(batch_id,owner_id)


def status(batch_id: str, owner_id: int) -> dict[str,Any]:
    if not owner_id:
        raise PermissionError("请登录后查看批量任务")
    ensure_tables()
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT batch_id,total_items,status,created_at,finished_at,client_key FROM vr_batch_requests WHERE batch_id=%s AND owner_user_id=%s",
                    (batch_id,owner_id))
        batch=cur.fetchone()
        if not batch:
            raise LookupError("任务不存在或无权访问")
        cur.execute("""SELECT status,COUNT(*) n FROM vr_batch_parts WHERE batch_id=%s GROUP BY status""",(batch_id,))
        counts={r["status"]:r["n"] for r in cur.fetchall()}
        cur.execute("SELECT COUNT(*) n FROM vr_batch_parts WHERE batch_id=%s",(batch_id,))
        total_parts=cur.fetchone()["n"]
        # Review jobs with partial results retain their successful rows. Count
        # failed *videos*, not failed child batches, and never guess if a child
        # lacks a trusted completion summary.
        cur.execute("""SELECT p.status, j.video_count, j.error_summary AS job_error
            FROM vr_batch_parts p LEFT JOIN vr_jobs j ON p.job_id=j.job_id
            WHERE p.batch_id=%s""",(batch_id,))
        completed_items=0
        failed_items=0
        unknown_counts=False
        for row in cur.fetchall():
            if row["status"]=="done":
                completed_items += int(row["video_count"] or 0)
            elif row["status"]=="done_partial":
                match=re.search(r"(\d+)\s*/\s*(\d+)\s*个素材审核未完成",row["job_error"] or "")
                if not match or int(row["video_count"] or 0)!=int(match.group(2)):
                    unknown_counts=True
                    continue
                failures=int(match.group(1))
                if failures<0 or failures>int(match.group(2)):
                    unknown_counts=True
                    continue
                completed_items+=int(match.group(2))-failures
                failed_items+=failures
        if batch["status"] in ("success","partial") and completed_items+failed_items!=int(batch["total_items"]):
            unknown_counts=True
        cur.execute("SELECT job_id,status,error_summary FROM vr_batch_parts WHERE batch_id=%s AND (job_id IS NOT NULL OR status='attention') ORDER BY part_index LIMIT 100",(batch_id,))
        details=[{"job_id":r["job_id"],"status":r["status"],"error":r["error_summary"]} for r in cur.fetchall()]
        return {"ok":True,"batch_id":batch_id,"status":batch["status"],
                "is_retry":str(batch["client_key"] or "").startswith("retry-"),
                "total_items":batch["total_items"],"total_parts":total_parts,
                "completed_items":None if unknown_counts else completed_items,
                "failed_items":None if unknown_counts else failed_items,
                "parts":counts,"jobs":details,"created_at":str(batch["created_at"]),
                "finished_at":str(batch["finished_at"]) if batch["finished_at"] else None}


def list_own(owner_id: int, limit: int=20) -> list[dict[str,Any]]:
    ensure_tables()
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT batch_id FROM vr_batch_requests WHERE owner_user_id=%s ORDER BY created_at DESC LIMIT %s",(owner_id,min(max(1,limit),50)))
        ids=[r["batch_id"] for r in cur.fetchall()]
    return [status(id,owner_id) for id in ids]


def _reconcile() -> None:
    """Unknown dispatches remain paused: never blindly repeat paid work."""
    with db_conn() as c,c.cursor() as cur:
        cur.execute("""SELECT p.batch_id,p.part_index,p.job_id,p.status FROM vr_batch_parts p
            WHERE p.status IN ('running','dispatching') ORDER BY p.updated_at LIMIT 100""")
        rows=cur.fetchall()
    for part in rows:
        bid,idx,jid,phase=part["batch_id"],part["part_index"],part["job_id"],part["status"]
        if not jid:
            # A process could have started between claim and recording job_id.
            # Manual reconciliation is required: safe, not falsely successful.
            if phase == "dispatching":
                with db_conn() as c,c.cursor() as cur:
                    cur.execute("UPDATE vr_batch_parts SET status='attention',error_summary='提交状态不明确，请人工核查后台任务，禁止自动重审' WHERE batch_id=%s AND part_index=%s AND status='dispatching'",(bid,idx))
                _pause(bid,"后端中途重启，提交状态不明确")
            continue
        try:
            info=service.get_job_status(jid)
            state=info["status"]
        except Exception as e:
            log.warning("batch status probe failed bid=%s part=%s: %s",bid,idx,e)
            continue
        if state not in FINAL:continue
        # A partly completed child contains valuable reviewed results. The
        # 1-2 failed URLs are recorded but NEVER auto-resubmitted. Continue
        # other *unsubmitted* children, rather than halting thousands of videos.
        phase = "done" if state=="success" else ("done_partial" if state=="partial" else "attention")
        with db_conn() as c,c.cursor() as cur:
            cur.execute("""UPDATE vr_batch_parts SET status=%s,error_summary=%s,
                updated_at=NOW(6) WHERE batch_id=%s AND part_index=%s AND status='running'""",
                        (phase,"" if phase=="done" else f"审核结果 {state}，请检查子任务报告；不会自动重复付费",bid,idx))
        if phase=="attention":
            _pause(bid,f"子任务 {jid} 返回 {state}")


def _pause(batch_id: str, message: str) -> None:
    # Fail closed: a broken link or ambiguous model dispatch stops this whole
    # manifest, rather than creating thousands of repeated billable failures.
    with db_conn() as c,c.cursor() as cur:
        cur.execute("UPDATE vr_batch_requests SET status='attention',finished_at=NOW(6) WHERE batch_id=%s AND status='queued'",(batch_id,))
    log.warning("review batch paused batch_id=%s reason=%s",batch_id,message[:180])


def _resolve_verified_candidates(payload: dict, owner_id: int) -> dict:
    """Central Mac mini only: fail closed before ANY paid model operation."""
    rows = payload.pop("catalog_candidates", [])
    if not rows:
        return payload
    from backend.auth.service import public_user
    from backend.plugins.tools_xmp_creative.catalog_read import lookup_by_local_ids
    from backend.plugins.tools_xmp_creative.materials import resolve as official_resolve
    from backend.plugins.tools_video_review.catalog_candidates import validate_catalog_candidates
    with db_conn() as conn,conn.cursor() as cur:
        cur.execute("SELECT * FROM users WHERE id=%s AND status=1 AND deleted_at IS NULL",(owner_id,))
        row=cur.fetchone()
        if not row:
            raise ValueError("提交用户已停用，禁止调用 XMP 或审核模型")
        current_user=public_user(cur,row)
    if "tools.xmp-creative" not in current_user["permissions"] or (
        "tools.video-review" not in current_user["permissions"]
    ):
        raise ValueError("账号缺少XMP或视频审核模块权限，未提交付费审核")
    names=[]
    # official_resolve force=True MUST run on the approved central server, which
    # alone owns XMP credentials; clients only submit candidate snapshots to MySQL.
    def live(ids):
        return official_resolve(ids,current_user,force=True)
    hints = validate_catalog_candidates(
        rows,payload.get("urls") or [],current_user,
        lookup=lookup_by_local_ids,live_lookup=live)
    if len(hints) != len(rows):
        raise ValueError("中央素材候选复核数量不匹配，未提交审核")
    payload["materials"] = hints
    return payload


def _dispatch_once() -> None:
    _reconcile()
    # Refuse to dispatch past the live capacity limit. Reserve at most one
    # batch per scheduler tick to avoid several races with /start.
    if len(service.list_running_job_ids())>=service.max_concurrent_jobs():return
    # After a backend restart, old detached workers are no longer recorded in
    # this process's _jobs dict. MySQL records still count toward capacity.
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT COUNT(*) n FROM vr_jobs WHERE status='running'")
        running=int(cur.fetchone()["n"])
    if running >= service.max_concurrent_jobs():
        return
    with db_conn() as c,c.cursor() as cur:
        cur.execute("""SELECT p.batch_id,p.part_index,p.payload_json,b.options_json,b.owner_user_id
            FROM vr_batch_parts p JOIN vr_batch_requests b ON b.batch_id=p.batch_id
            WHERE p.status='queued' AND b.status='queued'
            ORDER BY b.created_at,p.part_index LIMIT 1 FOR UPDATE SKIP LOCKED""")
        row=cur.fetchone()
        if not row:return
        cur.execute("""SELECT status FROM users WHERE id=%s FOR UPDATE""",(row["owner_user_id"],))
        owner=cur.fetchone()
        if not owner or int(owner["status"]) != 1:
            batch_to_pause=row["batch_id"]
        else:
            batch_to_pause=None
            cur.execute("""UPDATE vr_batch_parts SET status='dispatching',updated_at=NOW(6)
                           WHERE batch_id=%s AND part_index=%s AND status='queued'""",
                        (row["batch_id"],row["part_index"]))
    bid,idx=row["batch_id"],row["part_index"]
    if batch_to_pause:
        _pause(bid,"账号已停用或不存在")
        return
    payload={**json.loads(row["payload_json"]),**json.loads(row["options_json"]),
             "owner_user_id":int(row["owner_user_id"])}
    try:
        # Never send paid work until central owner checks official XMP state,
        # folder permissions, Local ID, filename and canonical video URL.
        payload=_resolve_verified_candidates(payload,int(row["owner_user_id"]))
        out=service.start_job(payload)
        job_id=out["job_id"]
    except service.ReviewNotStarted as exc:
        # Preflight explicitly guarantees that paid work never started; pause
        # for user intervention, rather than hammering invalid inputs.
        with db_conn() as c,c.cursor() as cur:
            cur.execute("UPDATE vr_batch_parts SET status='attention',error_summary=%s WHERE batch_id=%s AND part_index=%s",
                        (str(exc)[:450],bid,idx))
        _pause(bid,str(exc))
        return
    except Exception as exc:
        # A rejected XMP candidate has not invoked the paid model; leave the
        # queue paused with a clear reason rather than reporting ambiguity.
        from fastapi import HTTPException
        if isinstance(exc,(HTTPException,ValueError)):
            message=str(exc.detail if isinstance(exc,HTTPException) else exc)
            with db_conn() as c,c.cursor() as cur:
                cur.execute("UPDATE vr_batch_parts SET status='attention',error_summary=%s WHERE batch_id=%s AND part_index=%s",
                            (message[:450],bid,idx))
            _pause(bid,message)
            return
        log.exception("ambiguous batch dispatch: %s/%s",bid,idx)
        with db_conn() as c,c.cursor() as cur:
            cur.execute("UPDATE vr_batch_parts SET status='attention',error_summary=%s WHERE batch_id=%s AND part_index=%s",
                        (("提交状态不明，禁止自动重复扣费: "+str(exc))[:450],bid,idx))
        _pause(bid,str(exc))
        return
    with db_conn() as c,c.cursor() as cur:
        cur.execute("""UPDATE vr_batch_parts SET job_id=%s,status='running',updated_at=NOW(6)
            WHERE batch_id=%s AND part_index=%s AND status='dispatching'""",(job_id,bid,idx))


def _finalize() -> None:
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT batch_id FROM vr_batch_requests WHERE status='queued' LIMIT 100")
        batches=[r["batch_id"] for r in cur.fetchall()]
        for bid in batches:
            cur.execute("SELECT status,COUNT(*) n FROM vr_batch_parts WHERE batch_id=%s GROUP BY status",(bid,))
            counts={r["status"]:r["n"] for r in cur.fetchall()}
            if counts.get("queued",0) or counts.get("running",0) or counts.get("dispatching",0):continue
            state=("attention" if counts.get("attention",0)
                   else "partial" if counts.get("done_partial",0)
                   else "success")
            cur.execute("UPDATE vr_batch_requests SET status=%s,finished_at=NOW(6) WHERE batch_id=%s AND status='queued'",(state,bid))


def _loop() -> None:
    while not _stop.is_set():
        try:
            _dispatch_once()
            _finalize()
        except Exception:
            log.exception("review batch dispatcher tick failed; queue remains durable")
        _wake.wait(timeout=5)
        _wake.clear()


def start() -> None:
    global _thread
    if not enabled():return
    if not service._detached_worker_enabled():
        raise RuntimeError("必须先启用独立审核 Worker")
    with _lock:
        if _thread is not None and _thread.is_alive():return
        ensure_tables()
        _stop.clear()
        _thread=threading.Thread(target=_loop,name="eva-review-batch-dispatcher",daemon=True)
        _thread.start()


def shutdown() -> None:
    _stop.set()
    _wake.set()
