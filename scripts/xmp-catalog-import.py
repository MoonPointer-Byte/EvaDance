#!/usr/bin/env python3
"""Import completed XMP snapshot JSON into shared central MySQL catalog.

Dry-run by default. Only run --apply on the selected central XMP sync host,
after a database backup and manual migration database/028_xmp_central_catalog.sql.
Safe to re-run: newer snapshot data wins; old file artifacts are never deleted.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from datetime import datetime
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", required=True, type=Path,
                        help="Central host data/tools/xmp-creative folder")
    parser.add_argument("--apply", action="store_true",
                        help="Actually upsert into xc_material_catalog")
    parser.add_argument("--confirm-host",
                        help="Required with --apply: exact current hostname")
    parser.add_argument("--limit-files", type=int, default=0)
    args = parser.parse_args()
    root = args.source_root.expanduser().resolve(strict=True)
    if not root.is_dir() or root.name != "xmp-creative":
        parser.error("source-root must be the existing central xmp-creative directory")
    if args.apply and args.confirm_host != socket.gethostname():
        parser.error("--apply requires --confirm-host matching the current machine")
    if args.limit_files < 0:
        parser.error("limit-files must be non-negative")
    if args.apply:
        # Cross-process exclusion on the selected XMP host; lock is released on exit.
        import fcntl
        lock_fd = os.open(root/".central-catalog-import.lock",
                          os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("SKIP_ANOTHER_CATALOG_IMPORT_RUNNING")
            return 0
    state_path = root/".central-catalog-import-state.json"
    state: dict = {}
    if state_path.is_file():
        state = json.loads(state_path.read_text())
    paths = sorted(root.glob("*/materials_*.json"),
                   key=lambda p: (p.stat().st_mtime, str(p)))
    if args.limit_files:
        paths = paths[:args.limit_files]
    if args.apply:
        # Import only on a central host; no implicit database migration or DDL.
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from backend.plugins.tools_xmp_creative.catalog import normalize, batch_upsert, _query
        try:
            _query("SELECT COUNT(*) AS n FROM xc_material_catalog", one=True)
        except Exception as exc:
            raise SystemExit("STOP: install central-catalog SQL migration on the "
                             "central database before importing") from exc
    print(f"MODE={'APPLY' if args.apply else 'DRY-RUN'} HOST={socket.gethostname()} "
          f"SNAPSHOTS={len(paths)}", flush=True)
    attempted, processed, normalized, skipped = 0, 0, 0, 0
    for path in paths:
        if path.name.endswith("_recovered.json"):
            print("SKIP_RECOVERED_ARTIFACT", path.name)
            skipped += 1
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            print("SKIP_UNSAFE_FILE",path.name); skipped += 1;continue
        if path.stat().st_size > 64 * 1024 * 1024:
            print("SKIP_OVERSIZED_FILE",path.name); skipped += 1;continue
        rel=str(path.relative_to(root))
        file_marker=f"{path.stat().st_size}:{path.stat().st_mtime_ns}"
        if args.apply and state.get(rel)==file_marker:
            continue
        try:
            doc=json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
                raise ValueError("not a completed material snapshot")
            if doc.get("complete") is False:
                raise ValueError("unfinished staged sync; wait for completion")
            # Unknown or personal folder types must never be imported as enterprise.
            if str(doc.get("folder_type")) != "2":
                raise ValueError("not an explicitly marked enterprise snapshot")
            rows=doc["items"]
            if doc.get("count") is not None and int(doc["count"]) != len(rows):
                raise ValueError("snapshot item count mismatch")
            fetched=str(doc.get("fetched_at") or "").strip()
            snapshot=datetime.fromisoformat(fetched.replace("T"," ")[:19])
            stamp=snapshot.strftime("%Y-%m-%d %H:%M:%S")
        except (OSError,ValueError,TypeError,KeyError) as exc:
            print("SKIP_INCOMPLETE_OR_UNVERIFIED",rel,type(exc).__name__,flush=True)
            skipped+=1
            continue
        attempted+=len(rows)
        if not args.apply:
            print("DRY_RUN_VALID_SNAPSHOT",rel,"materials",len(rows),flush=True)
            processed+=1
            continue
        buffer=[]
        for item in rows:
            if not isinstance(item,dict):
                continue
            try:
                r=normalize(item,folder_type=2,snapshot_at=stamp)
            except ValueError:
                r=None
            if r is not None:
                buffer.append(r)
                if len(buffer)==250:
                    normalized+=batch_upsert(buffer);buffer=[]
        if buffer:
            normalized+=batch_upsert(buffer)
        # Commit marker after all rows from each successful snapshot were committed.
        state[rel]=file_marker
        tmp=state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state,ensure_ascii=False,indent=2)+"\n")
        os.chmod(tmp,0o600)
        os.replace(tmp,state_path)
        processed+=1
        print("IMPORTED",rel,"snapshot_rows",len(rows),flush=True)
    print("SUMMARY",dict(processed_files=processed,skipped_files=skipped,
                         snapshot_rows=attempted,upserted_rows=normalized,
                         changed_database=bool(args.apply)),flush=True)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
