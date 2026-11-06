"""Safe one-time import of a *previously successful* XMP job to central catalog.

Default mode is READ ONLY; --apply is allowed only on the approved Mac mini
with zero running XMP jobs and a verified receipt. Does not call XMP API,
delete materials, or mark an incomplete job successful.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


def _sha(path: Path) -> str:
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""):
            h.update(chunk)
    return h.hexdigest()


def inspect(job_id: str, *, apply: bool = False) -> dict:
    from backend.bootstrap import bootstrap_environment
    bootstrap_environment()
    from backend.db import db_conn
    from backend.plugins.tools_xmp_creative.broker_policy import (
        data_root, host, node, require_owner,
    )
    from backend.plugins.tools_xmp_creative.central_catalog_writer import publish_in_transaction

    if apply:
        require_owner()
    with db_conn() as conn,conn.cursor() as cur:
        cur.execute("START TRANSACTION READ ONLY")
        cur.execute(
            "SELECT job_id,status,item_count,artifact_path FROM xc_jobs WHERE job_id=%s",
            (job_id,),
        )
        job=cur.fetchone()
        cur.execute(
            "SELECT job_id,start_date,end_date,status FROM xc_jobs "
            "WHERE status IN ('running','queued')"
        )
        active_jobs=cur.fetchall()
        active=len(active_jobs)
        cur.execute("SELECT COUNT(*) AS n,MAX(snapshot_at) AS latest FROM xc_material_catalog")
        before=cur.fetchone()
        conn.rollback()
    if not job or job["status"] != "done" or not job["artifact_path"]:
        raise ValueError("只允许补录状态为 done、有正式文件的历史任务")
    base=data_root().resolve(strict=True)
    source_path=Path(job["artifact_path"])
    if source_path.is_symlink():
        raise ValueError("历史任务报告不能是符号链接")
    artifact=source_path.resolve(strict=True)
    if not artifact.is_relative_to(base):
        raise ValueError("报告文件必须位于经验证的 Mac mini 素材目录")
    csv_path=artifact.with_suffix(".csv")
    receipt_path=artifact.with_suffix(artifact.suffix+".receipt.json")
    for path in (csv_path,receipt_path):
        if not path.is_file() or path.is_symlink():
            raise ValueError("历史同步缺少校验文件")
    receipt=json.loads(receipt_path.read_text(encoding="utf-8"))
    if (receipt.get("source_node_id") != node()
        or receipt.get("source_host") != host()
        or receipt.get("json_sha256") != _sha(artifact)
        or receipt.get("csv_sha256") != _sha(csv_path)):
        raise ValueError("来源主机或校验散列不匹配，拒绝导入")
    result=json.loads(artifact.read_text(encoding="utf-8"))
    items=result.get("items")
    if not result.get("complete") or result.get("job_id")!=job_id:
        raise ValueError("任务文件未完整封存")
    if not isinstance(items,list) or len(items)!=job["item_count"]:
        raise ValueError("任务记录数和文件内容不一致")
    folder_type=int(result.get("folder_type") or 0)
    if folder_type!=2:
        raise ValueError("只能补录企业素材")
    videos=sum(str(row.get("material_type") or "")=="video" for row in items)
    info={
        "job_id":job_id,"fetched_count":len(items),"enterprise_videos":videos,
        "active_jobs":active,"catalog_before":before,
        "dry_run":not apply,
    }
    if not apply:
        return info
    # Other dates may be fetched in parallel: this only reads a verified,
    # complete artifact and writes the *separate* catalog table. Reject an
    # overlapping running date because it could publish a newer result.
    from datetime import date
    scope_start=date.fromisoformat(result["start_date"])
    scope_end=date.fromisoformat(result["end_date"])
    for task in active_jobs:
        begin,end=task.get("start_date"),task.get("end_date")
        if begin and end:
            begin=date.fromisoformat(str(begin))
            end=date.fromisoformat(str(end))
            if begin<=scope_end and scope_start<=end:
                raise RuntimeError(
                    f"正在执行范围重叠的同步任务 {task['job_id']}，暂不回填此日期")
        else:
            # Unknown scope cannot be proven disjoint.
            raise RuntimeError("存在未标明日期的活动同步任务，暂不并行回填")
    # Import and catalog snapshot update occur atomically.
    with db_conn() as conn,conn.cursor() as cur:
        inserted=publish_in_transaction(cur,items,folder_type=2)
        info["catalog_upserted"]=inserted
    with db_conn() as conn,conn.cursor() as cur:
        cur.execute("START TRANSACTION READ ONLY")
        cur.execute("SELECT COUNT(*) AS n,MAX(snapshot_at) AS latest FROM xc_material_catalog")
        info["catalog_after"]=cur.fetchone()
        conn.rollback()
    return info


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id",required=True)
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    result=inspect(args.job_id,apply=args.apply)
    print(json.dumps(result,default=str,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
