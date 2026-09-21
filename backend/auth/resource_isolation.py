"""资源中心文件隔离：非特权账号只能看自己产生的记录。"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from backend.db import fetchall
from backend.paths import PROJECT_ROOT

_VR_REPORTS_REL = Path("data") / "tools" / "video-review" / "reports"
_JOB_ID_RE = re.compile(r"^([0-9a-f]{16})", re.I)


def can_view_all_resources(user: dict[str, Any] | None) -> bool:
    """美团账号与系统管理员可查看全部资源文件。"""
    if not user:
        return False
    if user.get("is_admin"):
        return True
    display = str(user.get("display_name") or "").strip()
    username = str(user.get("username") or "").strip().lower()
    if display == "美团" or username in {"111", "meituan"}:
        return True
    extra = (os.environ.get("RESOURCE_VIEW_ALL_USERNAMES") or "").strip()
    if extra:
        allowed = {x.strip().lower() for x in extra.split(",") if x.strip()}
        if username in allowed or display.lower() in allowed:
            return True
    return False


def video_review_reports_root() -> Path:
    return (PROJECT_ROOT / _VR_REPORTS_REL).resolve()


def is_video_review_report_path(path: Path | str) -> bool:
    try:
        p = Path(path).resolve()
        root = video_review_reports_root()
        p.relative_to(root)
        return p.is_file() and p.suffix.lower() == ".xlsx"
    except (ValueError, OSError):
        return False


def _job_id_from_report_name(name: str) -> str | None:
    m = _JOB_ID_RE.match(str(name or "").strip())
    return m.group(1).lower() if m else None


def _owner_job_index(owner_user_id: int) -> tuple[set[str], set[str]]:
    """返回 (允许的绝对路径, 允许的 job_id)。"""
    rows = (
        fetchall(
            "SELECT job_id, report_paths_json FROM vr_jobs WHERE owner_user_id=%s",
            (int(owner_user_id),),
        )
        or []
    )
    paths: set[str] = set()
    job_ids: set[str] = set()
    for row in rows:
        jid = str(row.get("job_id") or "").strip().lower()
        if jid:
            job_ids.add(jid)
        try:
            raw_paths = json.loads(row.get("report_paths_json") or "[]")
        except Exception:  # noqa: BLE001
            raw_paths = []
        if not isinstance(raw_paths, list):
            continue
        for item in raw_paths:
            try:
                paths.add(str(Path(str(item)).resolve()))
            except (TypeError, ValueError, OSError):
                continue
    return paths, job_ids


def user_can_access_video_review_report(
    user: dict[str, Any] | None,
    *,
    path: Path | str,
    name: str | None = None,
) -> bool:
    if can_view_all_resources(user):
        return True
    if not user or user.get("id") is None:
        return False
    try:
        owner_id = int(user["id"])
    except (TypeError, ValueError, KeyError):
        return False

    file_name = name or Path(path).name
    try:
        abs_path = str(Path(path).resolve())
    except (TypeError, ValueError, OSError):
        abs_path = str(path)

    allowed_paths, job_ids = _owner_job_index(owner_id)
    if abs_path in allowed_paths:
        return True
    jid = _job_id_from_report_name(file_name)
    return bool(jid and jid in job_ids)


def filter_video_review_resource_files(
    files: list[dict[str, Any]],
    user: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if can_view_all_resources(user):
        return files
    if not user or user.get("id") is None:
        return []
    out: list[dict[str, Any]] = []
    for item in files:
        path = item.get("path") or ""
        name = item.get("name") or Path(str(path)).name
        if user_can_access_video_review_report(user, path=path, name=str(name)):
            out.append(item)
    return out
