"""资源中心：自动化 / 工具执行留痕。"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.paths import CONFIG_PATH, PROJECT_ROOT
from backend.assignment_agent.session_storage import get_data_root, list_assignment_sessions
from backend.integrations.feishu_scraper.settings import load_config as load_root_config
from backend.integrations.satori_scraper.config_manager import list_output_files, load_config as load_satori_config

router = APIRouter()


def _file_info(path: Path) -> dict[str, Any]:
    stat = path.stat() if path.exists() else None
    return {
        "name": path.name,
        "path": str(path),
        "size": stat.st_size if stat else 0,
        "size_kb": (stat.st_size // 1024) if stat else 0,
        "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds") if stat else None,
    }


def _guess_date_from_name(name: str) -> str | None:
    # satori_bi_20260902_142422.csv / 2026-09-02_xxx
    import re

    m = re.search(r"(20\d{2})-(\d{2})-(\d{2})", name)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"(20\d{2})(\d{2})(\d{2})", name)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


@router.get("/automation")
def automation_resources():
    """自动化留痕：优化师分配 → 日期 → 第 N 次会话 → 文件。"""
    config = load_root_config(CONFIG_PATH)
    root = get_data_root(config.get("assignment", {}))
    if not root.is_absolute():
        root = PROJECT_ROOT / root

    sessions = list_assignment_sessions(str(root))
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for session in sessions:
        date_key = session.get("assignment_date") or "unknown"
        files = [_file_info(Path(p)) for p in session.get("files") or []]
        by_date[date_key].append(
            {
                "folder": session.get("folder"),
                "label": session.get("label"),
                "run_no": session.get("run_no"),
                "count": session.get("count"),
                "total_size_kb": session.get("total_size_kb"),
                "meta": session.get("meta") or {},
                "files": files,
            }
        )

    dates = []
    for date_key in sorted(by_date.keys(), reverse=True):
        runs = sorted(by_date[date_key], key=lambda x: x.get("run_no") or 0, reverse=True)
        dates.append(
            {
                "date": date_key,
                "session_count": len(runs),
                "file_count": sum(len(r.get("files") or []) for r in runs),
                "sessions": runs,
            }
        )

    return {
        "modules": [
            {
                "code": "assignment",
                "name": "优化师分配",
                "description": "分配分析与回写产生的会话留痕",
                "route_path": "/resources/automation/assignment",
                "date_count": len(dates),
                "dates": dates,
            }
        ]
    }


@router.get("/automation/assignment")
def automation_assignment_resources():
    data = automation_resources()
    modules = data.get("modules") or []
    if not modules:
        return {"module": None, "dates": []}
    module = modules[0]
    return {"module": module, "dates": module.get("dates") or []}


@router.get("/automation/assignment/{date}")
def automation_assignment_by_date(date: str):
    data = automation_assignment_resources()
    for item in data.get("dates") or []:
        if item.get("date") == date:
            return {"date": date, "module": data.get("module"), **item}
    raise HTTPException(status_code=404, detail=f"未找到日期 {date} 的分配留痕")


def _list_tool_files(paths: list[Path], source: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for path in paths:
        if not path.exists() or not path.is_file():
            continue
        info = _file_info(path)
        info["source"] = source
        info["date"] = _guess_date_from_name(path.name) or (
            datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()
        )
        items.append(info)
    return items


@router.get("/tools")
def tool_resources():
    """工具留痕：BI / 飞书抓取输出文件，按日期分组。"""
    config = load_satori_config(CONFIG_PATH)
    bi_paths = list_output_files(CONFIG_PATH, limit=100)
    # 相对路径时补全到项目根
    bi_abs = []
    for p in bi_paths:
        path = Path(p)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        bi_abs.append(path)

    feishu_cfg = (load_root_config(CONFIG_PATH).get("feishu") or {})
    feishu_dir = Path((feishu_cfg.get("output") or {}).get("dir") or "./data/feishu")
    if not feishu_dir.is_absolute():
        feishu_dir = PROJECT_ROOT / feishu_dir
    feishu_paths: list[Path] = []
    if feishu_dir.exists():
        feishu_paths = sorted(
            [p for p in feishu_dir.rglob("*") if p.is_file() and p.suffix.lower() in {".csv", ".xlsx", ".json"}],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:100]

    # 根 data 下非分配会话的 satori 文件也纳入 BI
    data_root = PROJECT_ROOT / "data"
    if data_root.exists():
        for p in data_root.glob("satori_bi_*.csv"):
            if p not in bi_abs:
                bi_abs.append(p)

    bi_files = _list_tool_files(bi_abs, "bi")
    feishu_files = _list_tool_files(feishu_paths, "feishu")

    def group_by_date(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for f in files:
            buckets[f.get("date") or "unknown"].append(f)
        out = []
        for date_key in sorted(buckets.keys(), reverse=True):
            out.append({"date": date_key, "files": buckets[date_key], "file_count": len(buckets[date_key])})
        return out

    return {
        "sources": [
            {
                "code": "bi",
                "name": "BI 数据抓取",
                "description": "Satori BI 抓取落盘文件",
                "route_path": "/resources/tools/bi",
                "file_count": len(bi_files),
                "dates": group_by_date(bi_files),
            },
            {
                "code": "feishu",
                "name": "飞书数据抓取",
                "description": "飞书多维表格抓取落盘文件",
                "route_path": "/resources/tools/feishu",
                "file_count": len(feishu_files),
                "dates": group_by_date(feishu_files),
            },
        ]
    }


@router.get("/tools/{source}")
def tool_resources_by_source(source: str):
    data = tool_resources()
    for item in data.get("sources") or []:
        if item.get("code") == source:
            return item
    raise HTTPException(status_code=404, detail=f"未知工具资源类型: {source}")


@router.get("/tools/{source}/{date}")
def tool_resources_by_source_date(source: str, date: str):
    item = tool_resources_by_source(source)
    for bucket in item.get("dates") or []:
        if bucket.get("date") == date:
            return {"source": item.get("code"), "name": item.get("name"), "date": date, **bucket}
    raise HTTPException(status_code=404, detail=f"未找到 {source} 在 {date} 的留痕")
