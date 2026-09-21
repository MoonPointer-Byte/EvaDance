"""资源中心：自动化 / 工具 / Agent 执行留痕。"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from backend.auth.resource_isolation import filter_video_review_resource_files
from backend.paths import CONFIG_PATH, PROJECT_ROOT
from backend.assignment_agent.session_storage import get_data_root, list_assignment_sessions
from backend.integrations.feishu_scraper.settings import load_config as load_root_config
from backend.integrations.satori_scraper.config_manager import list_output_files, load_config as load_satori_config

router = APIRouter()


def _request_user(request: Request | None) -> dict | None:
    if request is None:
        return None
    return getattr(request.state, "user", None) or None


def _apply_video_review_isolation(module: dict[str, Any], user: dict | None) -> dict[str, Any]:
    """非美团/非管理员：视频审核报告只保留本人任务产物。"""
    dates_out: list[dict[str, Any]] = []
    for bucket in module.get("dates") or []:
        files = filter_video_review_resource_files(list(bucket.get("files") or []), user)
        if not files:
            continue
        sessions = []
        for session in bucket.get("sessions") or []:
            s_files = filter_video_review_resource_files(list(session.get("files") or []), user)
            if not s_files:
                continue
            sessions.append({**session, "files": s_files, "count": len(s_files)})
        dates_out.append(
            {
                **bucket,
                "files": files,
                "file_count": len(files),
                "session_count": len(sessions) if sessions else bucket.get("session_count") or 0,
                "sessions": sessions or bucket.get("sessions") or [],
            }
        )
    return {
        **module,
        "dates": dates_out,
        "date_count": len(dates_out),
    }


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
    import re

    m = re.search(r"(20\d{2})-(\d{2})-(\d{2})", name)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"(20\d{2})(\d{2})(\d{2})", name)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


def _group_files_by_date(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in files:
        buckets[f.get("date") or "unknown"].append(f)
    out = []
    for date_key in sorted(buckets.keys(), reverse=True):
        out.append({"date": date_key, "files": buckets[date_key], "file_count": len(buckets[date_key])})
    return out


def _list_dir_tree_by_date(root: Path, *, max_files: int = 200) -> list[dict[str, Any]]:
    """data/<module>/<date>/run_xxx/* → 按日期聚合。"""
    if not root.exists():
        return []
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    count = 0
    for day_dir in sorted([p for p in root.iterdir() if p.is_dir()], reverse=True):
        date_key = day_dir.name if _guess_date_from_name(day_dir.name) or len(day_dir.name) == 10 else (
            _guess_date_from_name(day_dir.name) or "unknown"
        )
        for path in sorted(day_dir.rglob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True):
            if not path.is_file():
                continue
            info = _file_info(path)
            info["folder"] = str(path.parent.relative_to(PROJECT_ROOT)) if path.is_relative_to(PROJECT_ROOT) else str(path.parent)
            by_date[date_key].append(info)
            count += 1
            if count >= max_files:
                break
        if count >= max_files:
            break
    dates = []
    for date_key in sorted(by_date.keys(), reverse=True):
        files = by_date[date_key]
        dates.append(
            {
                "date": date_key,
                "file_count": len(files),
                "session_count": len({f.get("folder") for f in files}),
                "files": files,
                "sessions": [
                    {
                        "folder": folder,
                        "files": [f for f in files if f.get("folder") == folder],
                        "count": len([f for f in files if f.get("folder") == folder]),
                    }
                    for folder in sorted({f.get("folder") for f in files})
                ],
            }
        )
    return dates


def _assignment_module() -> dict[str, Any]:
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
        "code": "assignment",
        "name": "优化师分配",
        "description": "分配分析与回写产生的会话留痕",
        "route_path": "/resources/automation/assignment",
        "date_count": len(dates),
        "dates": dates,
    }


def _folder_module(
    *,
    code: str,
    name: str,
    description: str,
    rel_path: str,
    route_path: str,
) -> dict[str, Any]:
    root = PROJECT_ROOT / "data" / Path(rel_path)
    # data-analysis 多一层 source
    if code == "data-analysis" and root.exists():
        dates_all: list[dict[str, Any]] = []
        for src_dir in sorted([p for p in root.iterdir() if p.is_dir()]):
            dates_all.extend(_list_dir_tree_by_date(src_dir))
        # merge by date
        merged: dict[str, dict[str, Any]] = {}
        for bucket in dates_all:
            d = bucket["date"]
            if d not in merged:
                merged[d] = {
                    "date": d,
                    "file_count": 0,
                    "session_count": 0,
                    "files": [],
                    "sessions": [],
                }
            merged[d]["file_count"] += bucket.get("file_count") or 0
            merged[d]["session_count"] += bucket.get("session_count") or 0
            merged[d]["files"].extend(bucket.get("files") or [])
            merged[d]["sessions"].extend(bucket.get("sessions") or [])
        dates = [merged[k] for k in sorted(merged.keys(), reverse=True)]
    else:
        dates = _list_dir_tree_by_date(root)
    return {
        "code": code,
        "name": name,
        "description": description,
        "route_path": route_path,
        "date_count": len(dates),
        "dates": dates,
        "root": str(root),
    }


@router.get("/automation")
def automation_resources():
    modules = [
        _assignment_module(),
        _folder_module(
            code="auto-push",
            name="自动推送",
            description="飞书日报推送消息与结果留痕",
            rel_path="automation/auto-push",
            route_path="/resources/automation/auto-push",
        ),
        _folder_module(
            code="native-allocation",
            name="端原生剧目分配",
            description="dry-run 预览结果留痕",
            rel_path="automation/native-allocation",
            route_path="/resources/automation/native-allocation",
        ),
        _folder_module(
            code="scheduler",
            name="定时任务调度",
            description="自定义 Cron 流水线执行留痕",
            rel_path="automation/scheduler",
            route_path="/resources/automation/scheduler",
        ),
    ]
    return {"modules": modules}


@router.get("/automation/{code}")
def automation_module_resources(code: str):
    data = automation_resources()
    for module in data.get("modules") or []:
        if module.get("code") == code:
            return {"module": module, "dates": module.get("dates") or []}
    raise HTTPException(status_code=404, detail=f"未知自动化资源: {code}")


@router.get("/automation/{code}/{date}")
def automation_module_by_date(code: str, date: str):
    data = automation_module_resources(code)
    for item in data.get("dates") or []:
        if item.get("date") == date:
            return {"date": date, "module": data.get("module"), **item}
    raise HTTPException(status_code=404, detail=f"未找到日期 {date} 的留痕")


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


def build_tool_resources(*, user: dict | None = None, isolate_video_review: bool = True) -> dict[str, Any]:
    """工具留痕：BI / 飞书 / 数据分析 / 视频审核等。"""
    bi_paths = list_output_files(CONFIG_PATH, limit=100)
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

    data_root = PROJECT_ROOT / "data"
    if data_root.exists():
        for p in data_root.glob("satori_bi_*.csv"):
            if p not in bi_abs:
                bi_abs.append(p)

    bi_files = _list_tool_files(bi_abs, "bi")
    feishu_files = _list_tool_files(feishu_paths, "feishu")
    da_module = _folder_module(
        code="data-analysis",
        name="数据分析同步",
        description="BI→MySQL 同步预览与 meta 留痕",
        rel_path="tools/data-analysis",
        route_path="/resources/tools/data-analysis",
    )
    cv_module = _folder_module(
        code="csv-viewer",
        name="CSV 预览器",
        description="上传预览留痕",
        rel_path="tools/csv-viewer",
        route_path="/resources/tools/csv-viewer",
    )
    se_module = _folder_module(
        code="subtitle-extract",
        name="字幕提取",
        description="ASR 转写字幕与任务产物",
        rel_path="tools/subtitle-extract",
        route_path="/resources/tools/subtitle-extract",
    )
    vr_raw = _folder_module(
        code="video-review",
        name="视频审核",
        description="质检 Excel 报告（仅保留最终报告）",
        rel_path="tools/video-review/reports",
        route_path="/resources/tools/video-review",
    )
    vr_module = (
        _apply_video_review_isolation(vr_raw, user) if isolate_video_review else vr_raw
    )
    ve_module = _folder_module(
        code="video-edit",
        name="视频剪辑",
        description="剪辑导出成片（仅保留最终 mp4）",
        rel_path="tools/video-edit/exports",
        route_path="/resources/tools/video-edit",
    )
    xc_module = _folder_module(
        code="xmp-creative",
        name="XMP 创意视频",
        description="XMP 素材库视频列表 JSON/CSV",
        rel_path="tools/xmp-creative",
        route_path="/resources/tools/xmp-creative",
    )

    return {
        "sources": [
            {
                "code": "bi",
                "name": "BI 数据抓取",
                "description": "Satori BI 抓取落盘文件",
                "route_path": "/resources/tools/bi",
                "file_count": len(bi_files),
                "dates": _group_files_by_date(bi_files),
            },
            {
                "code": "feishu",
                "name": "飞书数据抓取",
                "description": "飞书多维表格抓取落盘文件",
                "route_path": "/resources/tools/feishu",
                "file_count": len(feishu_files),
                "dates": _group_files_by_date(feishu_files),
            },
            {
                "code": "data-analysis",
                "name": da_module["name"],
                "description": da_module["description"],
                "route_path": da_module["route_path"],
                "file_count": sum(d.get("file_count") or 0 for d in da_module.get("dates") or []),
                "dates": da_module.get("dates") or [],
            },
            {
                "code": "csv-viewer",
                "name": cv_module["name"],
                "description": cv_module["description"],
                "route_path": cv_module["route_path"],
                "file_count": sum(d.get("file_count") or 0 for d in cv_module.get("dates") or []),
                "dates": cv_module.get("dates") or [],
            },
            {
                "code": "subtitle-extract",
                "name": se_module["name"],
                "description": se_module["description"],
                "route_path": se_module["route_path"],
                "file_count": sum(d.get("file_count") or 0 for d in se_module.get("dates") or []),
                "dates": se_module.get("dates") or [],
            },
            {
                "code": "video-review",
                "name": vr_module["name"],
                "description": vr_module["description"],
                "route_path": vr_module["route_path"],
                "file_count": sum(d.get("file_count") or 0 for d in vr_module.get("dates") or []),
                "dates": vr_module.get("dates") or [],
            },
            {
                "code": "video-edit",
                "name": ve_module["name"],
                "description": ve_module["description"],
                "route_path": ve_module["route_path"],
                "file_count": sum(d.get("file_count") or 0 for d in ve_module.get("dates") or []),
                "dates": ve_module.get("dates") or [],
            },
            {
                "code": "xmp-creative",
                "name": xc_module["name"],
                "description": xc_module["description"],
                "route_path": xc_module["route_path"],
                "file_count": sum(d.get("file_count") or 0 for d in xc_module.get("dates") or []),
                "dates": xc_module.get("dates") or [],
            },
        ]
    }


@router.get("/tools")
def tool_resources(request: Request):
    return build_tool_resources(user=_request_user(request), isolate_video_review=True)


@router.get("/tools/{source}")
def tool_resources_by_source(source: str, request: Request):
    data = tool_resources(request)
    for item in data.get("sources") or []:
        if item.get("code") == source:
            return item
    raise HTTPException(status_code=404, detail=f"未知工具资源类型: {source}")


@router.get("/tools/{source}/{date}")
def tool_resources_by_source_date(source: str, date: str, request: Request):
    item = tool_resources_by_source(source, request)
    for bucket in item.get("dates") or []:
        if bucket.get("date") == date:
            return {"source": item.get("code"), "name": item.get("name"), "date": date, **bucket}
    raise HTTPException(status_code=404, detail=f"未找到 {source} 在 {date} 的留痕")


@router.get("/agent")
def agent_resources():
    root = PROJECT_ROOT / "data" / "agent_runs"
    files: list[dict[str, Any]] = []
    if root.exists():
        for path in sorted(root.glob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)[:100]:
            if path.is_file():
                info = _file_info(path)
                info["date"] = _guess_date_from_name(path.name) or (
                    datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()
                )
                files.append(info)
    return {
        "modules": [
            {
                "code": "agent_runs",
                "name": "平台 Agent",
                "description": "Agent 会话 run / events 留痕",
                "route_path": "/resources/agent/agent_runs",
                "file_count": len(files),
                "dates": _group_files_by_date(files),
            }
        ]
    }
