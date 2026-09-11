#!/usr/bin/env python3
"""视频审核压测 stub：不调 AI，快速写出假 xlsx，日志格式兼容 service 解析。"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--output", default="")
    ap.add_argument("inputs", nargs="*")
    # 忽略真实引擎的各种开关
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--frame-workers", type=int, default=0)
    ap.add_argument("--balanced", action="store_true")
    ap.add_argument("--low-spec", action="store_true")
    ap.add_argument("--batch-size", type=int, default=0)
    ap.add_argument("--batch-pause", type=float, default=0)
    ap.add_argument("--lang", default="")
    ap.add_argument("--no-blooper", action="store_true")
    ap.add_argument("--no-cncheck", action="store_true")
    ap.add_argument("--no-stylecheck", action="store_true")
    ap.add_argument("--no-contcheck", action="store_true")
    ap.add_argument("--no-violcheck", action="store_true")
    ap.add_argument("--viol-region", default="general")
    args, _unknown = ap.parse_known_args()

    out = Path(args.output) if args.output else Path("stub_report.xlsx")
    out.parent.mkdir(parents=True, exist_ok=True)

    # 模拟一点处理耗时（可调），便于观察并发槽位
    time.sleep(float(__import__("os").environ.get("VIDEO_REVIEW_STUB_SLEEP", "0.35")))

    try:
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "stub"
        ws.append(["input", "status", "note"])
        for p in args.inputs or ["(none)"]:
            ws.append([str(p), "ok", "stub engine — no AI"])
        wb.save(out)
    except Exception:
        # 无 openpyxl 时写最小 zip/xlsx 头不够可靠；退化为伪文件 + 仍打日志
        out.write_bytes(b"PK\x05\x06" + b"\x00" * 18)

    print(f"✅ [1/1] 报告已生成：\n{out.resolve()}", flush=True)
    print(f"stub done inputs={len(args.inputs or [])}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
