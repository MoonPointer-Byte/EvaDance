#!/usr/bin/env python3
"""压测：视频审核 30 并发（stub 无 AI）+ 字幕提取 10×140（mock ASR）。

用法（在项目根）:
  VIDEO_REVIEW_STUB_ENGINE=1 VIDEO_REVIEW_MAX_CONCURRENT=30 \\
  SUBTITLE_EXTRACT_MAX_CONCURRENT=8 \\
  ./.venv/bin/python scripts/loadtest/run_stress.py

可选:
  --vr-users 30 --se-batches 10 --se-per-batch 140
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TINY = ROOT / "scripts" / "loadtest" / "tiny.mp4"


def _banner(title: str) -> None:
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60, flush=True)


def run_video_review(users: int, timeout_sec: float) -> dict:
    from backend.plugins.tools_video_review import service as vr

    if not TINY.is_file():
        raise SystemExit(f"缺少样片: {TINY}")

    os.environ.setdefault("VIDEO_REVIEW_STUB_ENGINE", "1")
    os.environ["VIDEO_REVIEW_MAX_CONCURRENT"] = str(max(users, int(os.environ.get("VIDEO_REVIEW_MAX_CONCURRENT") or users)))

    limit = vr.max_concurrent_jobs()
    print(f"max_concurrent={limit} stub={os.environ.get('VIDEO_REVIEW_STUB_ENGINE')}")
    if limit < users:
        raise SystemExit(f"VIDEO_REVIEW_MAX_CONCURRENT={limit} < users={users}，请调高后重试")

    # 确保 stub key / settings 可读
    row = vr.ensure_vr_settings()
    if not (row.get("api_key") or os.environ.get("VIDEO_REVIEW_API_KEY")):
        os.environ["VIDEO_REVIEW_API_KEY"] = "stub-key-for-loadtest"

    started: list[str] = []
    errors: list[str] = []
    lock = threading.Lock()

    def one(i: int) -> str:
        payload = {
            "inputs": [str(TINY)],
            "mode": "low",
            "blooper": False,
            "cncheck": False,
            "stylecheck": False,
            "contcheck": False,
            "violcheck": False,
        }
        try:
            r = vr.start_job(payload)
            jid = str(r.get("job_id") or "")
            with lock:
                started.append(jid)
            return jid
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(f"user{i}: {exc}")
            raise

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=users) as pool:
        futs = [pool.submit(one, i) for i in range(users)]
        for f in as_completed(futs):
            try:
                f.result()
            except Exception:
                pass
    submit_ms = (time.time() - t0) * 1000
    print(f"submitted={len(started)} errors={len(errors)} submit_ms={submit_ms:.0f}")

    # 轮询至全部结束
    pending = set(started)
    deadline = time.time() + timeout_sec
    ok = failed = 0
    while pending and time.time() < deadline:
        done_now: list[str] = []
        for jid in list(pending):
            detail = vr.get_job(jid)
            st = str(detail.get("status") or "")
            if st in {"success", "failed", "cancelled", "stopped"}:
                done_now.append(jid)
                if st == "success":
                    ok += 1
                else:
                    failed += 1
                    err = detail.get("error_summary")
                    if err:
                        errors.append(f"{jid}: {err}")
        for jid in done_now:
            pending.discard(jid)
        if pending:
            time.sleep(0.25)

    elapsed = time.time() - t0
    result = {
        "users": users,
        "submitted": len(started),
        "success": ok,
        "failed": failed,
        "pending": len(pending),
        "errors": errors[:20],
        "elapsed_sec": round(elapsed, 2),
        "ok": len(pending) == 0 and failed == 0 and len(started) == users,
    }
    print(result)
    return result


def run_subtitle_batches(batches: int, per_batch: int, timeout_sec: float) -> dict:
    from backend.plugins.tools_subtitle_extract import service as se

    # 强制 mock，避免真实 ASR
    se.update_se_settings(asr_provider="mock", asr_model="mock", output_formats="srt,json")
    print(f"asr_provider=mock max_concurrent={se.max_concurrent_jobs()}")

    tiny = TINY.read_bytes()
    total = batches * per_batch
    job_ids: list[str] = []
    errors: list[str] = []
    lock = threading.Lock()

    def submit_one(batch: int, idx: int) -> str:
        name = f"batch{batch:02d}_ep{idx:03d}.mp4"
        try:
            r = se.transcribe_bytes(tiny, filename=name, language="zh")
            jid = str(r.get("job_id") or "")
            with lock:
                job_ids.append(jid)
            return jid
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(f"{name}: {exc}")
            raise

    t0 = time.time()
    # 按「10 个任务」分波提交，每波 140；提交并发略高于 ASR 池
    submit_workers = min(32, max(8, se.max_concurrent_jobs() * 2))
    for b in range(batches):
        with ThreadPoolExecutor(max_workers=submit_workers) as pool:
            futs = [pool.submit(submit_one, b, i) for i in range(per_batch)]
            for f in as_completed(futs):
                try:
                    f.result()
                except Exception:
                    pass
        print(f"  batch {b + 1}/{batches} submitted cumulative={len(job_ids)}", flush=True)

    print(f"all submitted={len(job_ids)} errors_on_submit={len(errors)}")

    pending = set(job_ids)
    deadline = time.time() + timeout_sec
    ok = failed = 0
    missing_srt = 0
    while pending and time.time() < deadline:
        done_now: list[str] = []
        for jid in list(pending):
            try:
                detail = se.get_job(jid)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{jid} get: {exc}")
                done_now.append(jid)
                failed += 1
                continue
            st = str(detail.get("status") or "")
            if st in {"success", "failed"}:
                done_now.append(jid)
                if st == "success":
                    ok += 1
                    files = detail.get("files") or []
                    preview = detail.get("srt_preview") or ""
                    if "subtitle.srt" not in files and not preview.startswith("1\n"):
                        missing_srt += 1
                else:
                    failed += 1
                    if detail.get("error_summary"):
                        errors.append(f"{jid}: {detail.get('error_summary')}")
        for jid in done_now:
            pending.discard(jid)
        if pending:
            time.sleep(0.4)
        done = total - len(pending)
        if done and done % 100 == 0:
            print(f"  progress {done}/{total}", flush=True)

    elapsed = time.time() - t0
    result = {
        "batches": batches,
        "per_batch": per_batch,
        "total": total,
        "submitted": len(job_ids),
        "success": ok,
        "failed": failed,
        "pending": len(pending),
        "missing_srt": missing_srt,
        "errors": errors[:30],
        "elapsed_sec": round(elapsed, 2),
        "ok": (
            len(pending) == 0
            and failed == 0
            and missing_srt == 0
            and len(job_ids) == total
        ),
    }
    print(result)
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-vr", action="store_true")
    ap.add_argument("--skip-se", action="store_true")
    ap.add_argument("--vr-users", type=int, default=30)
    ap.add_argument("--vr-timeout", type=float, default=180)
    ap.add_argument("--se-batches", type=int, default=10)
    ap.add_argument("--se-per-batch", type=int, default=140)
    ap.add_argument("--se-timeout", type=float, default=900)
    args = ap.parse_args()

    os.chdir(ROOT)
    results = {}

    if not args.skip_vr:
        _banner(f"Video Review concurrency ×{args.vr_users} (stub, no AI)")
        results["video_review"] = run_video_review(args.vr_users, args.vr_timeout)

    if not args.skip_se:
        _banner(
            f"Subtitle Extract {args.se_batches}×{args.se_per_batch} "
            f"= {args.se_batches * args.se_per_batch} (mock ASR)"
        )
        results["subtitle_extract"] = run_subtitle_batches(
            args.se_batches, args.se_per_batch, args.se_timeout
        )

    _banner("SUMMARY")
    all_ok = True
    for name, r in results.items():
        flag = "PASS" if r.get("ok") else "FAIL"
        print(f"{flag}  {name}: {r}")
        all_ok = all_ok and bool(r.get("ok"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
