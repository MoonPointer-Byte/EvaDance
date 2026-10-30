"""Cross-user XMP completion registry. Explicit opt-in; no migration on import.

Only official XMP scope + Local ID are eligible. A pending DB lease avoids two
different EVA clients launching a paid audit for the same rule and asset.
Completion requires a row-level validated persisted report (normal OR abnormal).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from backend.db import db_conn

log = logging.getLogger(__name__)
REVIEW_VERSION = re.compile(r"^vr2:[a-f0-9]{64}$")
SCOPE = re.compile(r"^[a-f0-9]{64}$")
LOCAL = re.compile(r"^[1-9][0-9]{0,19}$")


def enabled() -> bool:
    return os.getenv("EVA_SHARED_XMP_REVIEW_REGISTRY", "").lower() in ("1", "true", "yes")


def require_enabled() -> None:
    if not enabled():
        raise HTTPException(503, "中央质检历史尚未启用，未发起新的付费审核")


def official(m: dict[str, Any]) -> bool:
    return (m.get("platform") == "xmp"
            and m.get("metadata_source") in ("xmp_api", "sync_cache")
            and bool(SCOPE.fullmatch(str(m.get("metadata_scope") or "")))
            and bool(LOCAL.fullmatch(str(m.get("local_id") or "")))
            and bool(m.get("md5_file_id")))


def keys(materials: list[dict], version: str) -> list[tuple[str, str, str]]:
    if not REVIEW_VERSION.fullmatch(str(version or "")):
        raise HTTPException(422, "审核规则版本无效")
    out = []
    for m in materials:
        if not official(m):
            raise HTTPException(409, "存在未经官方确认的 XMP 素材身份，不能写入共享质检历史")
        out.append((str(m["metadata_scope"]), str(m["local_id"]), version))
    if len(out) != len(set(out)):
        raise HTTPException(409, "一次提交中不能重复包含相同 Local ID")
    if len(out) > 100:
        raise HTTPException(422, "单批质检素材不能超过100条")
    return sorted(out)


def query(materials: list[dict], version: str) -> dict[str, Any]:
    if not enabled():
        return {"ok": True, "completed": [], "pending": [], "registry_enabled": False}
    ids = keys(materials, version)
    if not ids:
        return {"ok": True, "completed": [], "pending": [], "registry_enabled": True}
    digests = {(str(m["metadata_scope"]), str(m["local_id"]), version): str(m["md5_file_id"])
               for m in materials}
    placeholders = ",".join(["(%s,%s,%s)"] * len(ids))
    flat = tuple(part for key in ids for part in key)
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(
                "SELECT metadata_scope,local_id,review_version,md5_file_id,state,lease_expires_at "
                "FROM vr_xmp_review_registry "
                "WHERE (metadata_scope,local_id,review_version) IN (" + placeholders + ")",
                flat)
            rows = list(cur.fetchall())
    now = datetime.now()
    completed = []
    pending = []
    for r in rows:
        info = {"metadata_scope": r["metadata_scope"], "local_id": r["local_id"]}
        expected = digests.get((str(r["metadata_scope"]), str(r["local_id"]), str(r["review_version"])))
        # An older completion for a replaced Local ID cannot certify new video bytes.
        if r["state"] == "completed" and expected == str(r["md5_file_id"] or ""):
            completed.append(info)
        elif r["state"] == "pending" and r["lease_expires_at"] and r["lease_expires_at"] > now:
            pending.append(info)
    return {"ok": True, "completed": completed, "pending": pending, "registry_enabled": True}


def reserve(materials: list[dict], version: str, job_id: str,
            owner_user_id: int | None) -> None:
    require_enabled()
    ids = keys(materials, version)
    if not ids:
        return
    # One atomic transaction for the entire batch: no partial reservations.
    with db_conn() as conn:
        with conn.cursor() as cur:
            for scope, lid, rev in ids:
                cur.execute(
                    "INSERT IGNORE INTO vr_xmp_review_registry "
                    "(metadata_scope,local_id,review_version,state,job_id,owner_user_id,lease_expires_at) "
                    "VALUES(%s,%s,%s,'failed','',NULL,NULL)", (scope, lid, rev))
                cur.execute(
                    "SELECT state,lease_expires_at,job_id FROM vr_xmp_review_registry "
                    "WHERE metadata_scope=%s AND local_id=%s AND review_version=%s FOR UPDATE",
                    (scope, lid, rev))
                current = cur.fetchone()
                if current["state"] == "completed":
                    raise HTTPException(409, "素材 " + lid + " 在相同规则下已完成质检，不再重复计费")
                if current["state"] == "pending" and current["lease_expires_at"] and current["lease_expires_at"] > datetime.now():
                    raise HTTPException(409, "素材 " + lid + " 已由其他同事提交审核，暂不重复启动")
                cur.execute(
                    "UPDATE vr_xmp_review_registry SET state='pending',job_id=%s,"
                    "owner_user_id=%s,lease_expires_at=DATE_ADD(NOW(),INTERVAL 8 HOUR),"
                    "completed_at=NULL,verdict='',report_sha256=NULL WHERE "
                    "metadata_scope=%s AND local_id=%s AND review_version=%s",
                    (job_id, owner_user_id, scope, lid, rev))


def release(job_id: str) -> None:
    """Called only if it is positively known that no model job was started."""
    if not enabled():
        return
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE vr_xmp_review_registry SET state='failed',lease_expires_at=NULL "
                        "WHERE job_id=%s AND state='pending'", (job_id,))


def validate_completed(materials: list[dict], paths: list[str], version: str) -> dict[tuple[str, str], tuple[str, str]]:
    """Only an exact unambiguous row match with validated xlsx is evidence."""
    import openpyxl
    expected = {(str(m["metadata_scope"]), str(m["local_id"])): m for m in materials if official(m)}
    matched: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for path in paths:
        file = Path(path)
        if not file.is_file() or file.suffix.lower() != ".xlsx":
            continue
        with file.open("rb") as report_stream:
            digest = hashlib.file_digest(report_stream, "sha256").hexdigest()
        wb = openpyxl.load_workbook(file, read_only=True, data_only=True)
        try:
            for ws in wb.worksheets:
                it = ws.iter_rows(values_only=True)
                head = list(next(it, ()))
                if not all(c in head for c in ("素材键", "Local ID", "原始文件名", "总体判定",
                                             "审核状态", "审核版本", "备注/错误")):
                    continue
                col = {c: head.index(c) for c in head}
                for row in it:
                    lid = str(row[col["Local ID"]] or "")
                    for key, m in expected.items():
                        if key[1] != lid or str(row[col["素材键"]] or "") != str(m.get("asset_key") or ""):
                            continue
                        if str(row[col["原始文件名"]] or "") != str(m.get("original_filename") or ""):
                            continue
                        if str(row[col["审核版本"]] or "") != version:
                            continue
                        if str(row[col["审核状态"]] or "") != "已完成" or row[col["备注/错误"]]:
                            continue
                        verdict = str(row[col["总体判定"]] or "")
                        if verdict not in ("OK", "正常", "异常"):
                            continue
                        matched.setdefault(key, []).append((verdict, digest))
        finally:
            wb.close()
    return {k: values[0] for k, values in matched.items() if len(values) == 1}


def finish(job_id: str, materials: list[dict], version: str,
           report_paths: list[str], status: str) -> int:
    """Idempotently confirm per-video reports, never task-level success alone."""
    if not enabled():
        return 0
    finished = validate_completed(materials, report_paths, version) if status in ("success", "partial") else {}
    with db_conn() as conn:
        with conn.cursor() as cur:
            for m in materials:
                if not official(m):
                    continue
                scope, lid = str(m["metadata_scope"]), str(m["local_id"])
                item = finished.get((scope, lid))
                cur.execute(
                    "UPDATE vr_xmp_review_registry SET state=%s,verdict=%s,"
                    "report_sha256=%s,completed_at=%s,lease_expires_at=NULL,"
                    "md5_file_id=%s WHERE metadata_scope=%s AND local_id=%s AND review_version=%s "
                    "AND job_id=%s AND state='pending'",
                    ("completed" if item else "failed", item[0] if item else "",
                     item[1] if item else None, datetime.now() if item else None,
                     str(m.get("md5_file_id") or ""), scope, lid, version, job_id))
    return len(finished)
