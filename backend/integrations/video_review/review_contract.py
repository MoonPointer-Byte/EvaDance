"""Versioned review evidence shared by runner, reports and the local completion cache."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

CONTRACT_VERSION = 2
FLAGS = ("blooper", "cncheck", "stylecheck", "contcheck", "violcheck")


def policy_version(settings, options, engine):
    mode = options.get("mode") or settings.get("default_mode") or "balanced"
    if mode not in {"turbo", "fast", "balanced", "low"}: mode = "balanced"
    dependencies = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name in ('api_errors.py', 'review_contract.py')
                    if (path := Path(engine).parent / name).is_file()}
    policy = {"dependencies": dependencies, "contract": CONTRACT_VERSION, "engine": hashlib.sha256(Path(engine).read_bytes()).hexdigest(),
              "model": settings["model"], "api_base": settings["api_base"].rstrip("/"),
              "mode": mode, "lang": options.get("lang") or settings.get("default_lang") or "",
              "viol_region": options.get("viol_region") or settings.get("default_viol_region") or "general",
              "soft_continue": bool(options.get("soft_continue") or mode == "turbo" or options.get("urls") or options.get("source_urls") or any(str(p).startswith(("http://","https://")) for p in options.get("inputs",[])))}
    for key in FLAGS: policy[key] = bool(options.get(key, settings.get("default_" + key, True)))
    return "vr2:" + hashlib.sha256(json.dumps(policy, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def report_outcome(paths, expected_count=None, expected_version=None):
    """Exit zero is not evidence. Read every persisted result row, not summary counts."""
    import openpyxl
    rows = []
    try:
        if not paths: raise ValueError("报告未生成或持久化失败")
        for path in paths:
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            try:
                for ws in wb:
                    data = ws.iter_rows(values_only=True)
                    headers = list(next(data, ()))
                    if headers[:2] == ["项目", "数值"]: continue
                    if not all(h in headers for h in ("总体判定", "备注/错误", "审核状态", "审核版本")):
                        raise ValueError("报告缺少新版完成证据")
                    for row in data:
                        if any(v is not None for v in row): rows.append(dict(zip(headers, row)))
            finally: wb.close()
        if not rows or (expected_count is not None and len(rows) != expected_count):
            raise ValueError("报告素材数与提交数不一致")
        completed = sum(r.get("审核状态") == "已完成" and not r.get("备注/错误") and (re.fullmatch(r"vr2:[a-f0-9]{64}", str(r.get("审核版本") or "")) is not None)
                        and (expected_version is None or r.get("审核版本") == expected_version)
                        and r.get("总体判定") in ("OK", "正常", "异常") for r in rows)
        status = "success" if completed == len(rows) else "partial" if completed else "failed"
        return {"status": status, "completed": completed, "total": len(rows),
                "error_summary": None if status == "success" else f"{len(rows)-completed}/{len(rows)} 个素材审核未完成；请查看报告异常原因"}
    except Exception as exc:
        return {"status": "failed", "completed": 0, "total": len(rows), "error_summary": f"报告验证失败：{exc}"}
