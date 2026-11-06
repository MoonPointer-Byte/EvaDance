"""Backfill completed Nov-05 and Nov-06 XMP jobs while later API reads continue.

Designed to run ONLY on the approved Mac mini, with the legacy crawler
already handling those dates. No XMP API calls, no new crawler or queue
worker, and no production Python process restart.
"""
from __future__ import annotations

from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import sys
import time

from backend.bootstrap import bootstrap_environment
from backend.db import db_conn
from backend.plugins.tools_xmp_creative.broker_policy import mode, require_owner
from tools.xmp_catalog_backfill import inspect

DAYS = ("2026-11-05", "2026-11-06")
STATE = Path("/Users/apple/.eva-admin-backups/xmp-catalog-backfill-20261106")
MINI_ROOT = Path("/Volumes/1T移动硬盘/Project0901/EvaDance-xmp-central-queue-20261106")


def latest_job(day: str) -> dict | None:
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute("START TRANSACTION READ ONLY")
        cur.execute(
            """SELECT job_id,status,item_count,created_at,finished_at
               FROM xc_jobs WHERE start_date=%s AND end_date=%s
                 AND created_at >= '2026-11-06 11:00:00'
               ORDER BY created_at DESC LIMIT 1""",
            (day, day),
        )
        result = cur.fetchone()
        conn.rollback()
    return result


def log(*parts) -> None:
    print(datetime.now().isoformat(timespec="seconds"), *parts, flush=True)


def main() -> int:
    assert Path.cwd().resolve() == MINI_ROOT.resolve(), "run from verified staging root"
    bootstrap_environment()
    assert mode() == "legacy", "only existing Mac mini legacy owner"
    require_owner()
    assert os.getenv("EVA_XMP_CENTRAL_QUEUE_WORKER", "0") == "0", "queue worker must stay OFF"
    STATE.mkdir(parents=True, exist_ok=True)
    fd = os.open(STATE / "monitor.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise RuntimeError("another backfill monitor already runs")
    try:
        for day in DAYS:
            marker=STATE / ("backfilled-"+day+".json")
            if marker.exists():
                record=json.loads(marker.read_text())
                if record.get("day") != day or not record.get("catalog_after"):
                    raise RuntimeError(f"invalid previous import ledger {marker}")
                log("ALREADY_BACKFILLED",day,record.get("job_id"))
                continue
            last_state = None
            while True:
                job = latest_job(day)
                state = job["status"] if job else "pending"
                ident = job["job_id"] if job else None
                if (state,ident) != last_state:
                    log("AWAIT_CRAWL",day,state,ident)
                    last_state = (state,ident)
                if state == "error":
                    raise RuntimeError(f"XMP {day} crawler failed; no import attempted")
                if state == "done":
                    log("START_VERIFIED_BACKFILL",day,ident)
                    # inspect() verifies receipt, hash, full item count, source
                    # owner, scope, and conflicting active dates; one atomic
                    # MySQL transaction inserts/updates the company catalog.
                    result = inspect(ident, apply=True)
                    assert result["catalog_upserted"] == result["enterprise_videos"]
                    record={"day":day,**result}
                    temporary=marker.with_suffix(".pending")
                    with temporary.open("x",encoding="utf-8") as f:
                        json.dump(record,f,default=str,ensure_ascii=False,indent=2)
                        f.flush()
                        os.fsync(f.fileno())
                    os.chmod(temporary,0o600)
                    os.replace(temporary,marker)
                    log("BACKFILL_COMMITTED",day,ident,
                        "videos",result["enterprise_videos"],
                        "catalog_after",result["catalog_after"])
                    break
                time.sleep(15)
        log("ALL_CATCHUP_BACKFILLS_COMPLETED",DAYS)
        return 0
    finally:
        fcntl.flock(fd,fcntl.LOCK_UN)
        os.close(fd)


if __name__ == "__main__":
    raise SystemExit(main())
