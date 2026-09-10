from __future__ import annotations

import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

from backend.db import db_conn
from backend.paths import PROJECT_ROOT

DATA_ROOT = PROJECT_ROOT / "data" / "tools" / "drama-workbench"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}


def ensure_schema() -> None:
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    sql = (PROJECT_ROOT / "database" / "015_drama_workbench.sql").read_text(encoding="utf-8")
    statements = [part.strip() for part in sql.split(";") if part.strip()]
    with db_conn() as conn:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
            cur.execute("SELECT COUNT(*) AS c FROM dw_rule_libraries")
            if int((cur.fetchone() or {}).get("c") or 0) == 0:
                for slot in range(1, 4):
                    cur.execute(
                        "INSERT INTO dw_rule_libraries(slot_no,name,created_by) VALUES(%s,%s,0)",
                        (slot, f"规则库{slot}"),
                    )
                    library_id = cur.lastrowid
                    for intensity in range(5, 0, -1):
                        cur.execute(
                            "INSERT INTO dw_rules(library_id,intensity,hook_keywords,breakpoint_keywords,updated_by) VALUES(%s,%s,'','',0)",
                            (library_id, intensity),
                        )


def _rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    ensure_schema()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return [dict(row) for row in (cur.fetchall() or [])]


def list_projects(keyword: str = "") -> list[dict[str, Any]]:
    query = "SELECT * FROM dw_projects"
    params: tuple[Any, ...] = ()
    if keyword.strip():
        query += " WHERE project_name LIKE %s OR drama_id LIKE %s OR asset_code LIKE %s"
        like = f"%{keyword.strip()}%"
        params = (like, like, like)
    return _rows(query + " ORDER BY created_at DESC", params)


def create_project(data: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    drama_id = str(data["drama_id"]).strip()
    drama_name = str(data["drama_name"]).strip()
    asset_code = str(data["asset_code"]).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", drama_id):
        raise ValueError("剧目 ID 只允许字母、数字、- 和 _")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", asset_code):
        raise ValueError("资产 Code 只允许字母、数字、- 和 _")
    project_name = f"{drama_id}-{drama_name}-{asset_code}"
    ensure_schema()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO dw_projects(drama_id,drama_name,asset_code,project_name,creator_id,creator_name) VALUES(%s,%s,%s,%s,%s,%s)",
                (drama_id, drama_name, asset_code, project_name, int(user["id"]), user.get("display_name") or user.get("username") or "用户"),
            )
            project_id = cur.lastrowid
    return get_project(project_id)


def get_project(project_id: int) -> dict[str, Any]:
    rows = _rows("SELECT * FROM dw_projects WHERE id=%s", (project_id,))
    if not rows:
        raise LookupError("项目不存在")
    item = rows[0]
    item["uploads"] = _rows("SELECT id,kind,original_name,file_size,item_count,status,created_at FROM dw_uploads WHERE project_id=%s ORDER BY created_at DESC", (project_id,))
    item["latest_job"] = (_rows("SELECT * FROM dw_edit_jobs WHERE project_id=%s ORDER BY created_at DESC LIMIT 1", (project_id,)) or [None])[0]
    return item


def resource_manifest(project_id: int, *, include_internal_paths: bool = False) -> dict[str, Any]:
    """返回与具体下游工具无关的项目资源清单。

    HTTP 默认只暴露逻辑 URI；同一后端内的受信工具可显式请求内部路径，
    再通过自身的素材登记函数复用文件，避免浏览器二次上传。
    """
    project = get_project(project_id)
    resources: list[dict[str, Any]] = []
    for kind, suffixes in (("episode", VIDEO_EXTS), ("subtitle", {".srt"})):
        folder_name = "episodes" if kind == "episode" else "subtitles"
        folder = DATA_ROOT / str(project_id) / folder_name / "files"
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir(), key=lambda item: item.name):
            if not path.is_file() or path.suffix.lower() not in suffixes:
                continue
            match = re.search(r"\d+", path.stem)
            item: dict[str, Any] = {
                "resource_id": f"dw:{project_id}:{kind}:{path.name}",
                "resource_uri": f"drama-workbench://projects/{project_id}/{folder_name}/{path.name}",
                "kind": kind,
                "filename": path.name,
                "episode": int(match.group()) if match else None,
                "size_bytes": path.stat().st_size,
            }
            if include_internal_paths:
                item["internal_path"] = str(path.resolve())
            resources.append(item)
    job = project.get("latest_job") or {}
    rule_library = None
    if job.get("rule_library_id"):
        rule_library = next(
            (item for item in libraries() if int(item["id"]) == int(job["rule_library_id"])),
            None,
        )
    return {
        "contract_version": "1.0",
        "project": {
            "project_id": int(project["id"]),
            "project_name": project["project_name"],
            "drama_id": project["drama_id"],
            "drama_name": project["drama_name"],
            "asset_code": project["asset_code"],
            "episode_count": int(project.get("episode_count") or 0),
            "subtitle_status": project.get("subtitle_status"),
        },
        "edit_config": {
            "material_size": job.get("material_size"),
            "material_count": job.get("material_count"),
            "rule_library": rule_library,
        },
        "resources": resources,
        "ready_for_transfer": bool(resources) and any(item["kind"] == "episode" for item in resources),
    }


def _safe_members(archive: zipfile.ZipFile, allowed: set[str]) -> list[zipfile.ZipInfo]:
    members: list[zipfile.ZipInfo] = []
    for info in archive.infolist():
        if info.is_dir() or info.filename.startswith("__MACOSX/"):
            continue
        path = Path(info.filename)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("ZIP 中包含不安全路径")
        if path.suffix.lower() in allowed:
            members.append(info)
    return members


def save_zip(project_id: int, kind: str, filename: str, raw: bytes) -> dict[str, Any]:
    if kind not in {"episodes", "subtitles"}:
        raise ValueError("不支持的上传类型")
    get_project(project_id)
    folder = DATA_ROOT / str(project_id) / kind
    folder.mkdir(parents=True, exist_ok=True)
    archive_path = folder / ("episodes.zip" if kind == "episodes" else "subtitles.zip")
    archive_path.write_bytes(raw)
    allowed = VIDEO_EXTS if kind == "episodes" else {".srt"}
    try:
        with zipfile.ZipFile(archive_path) as archive:
            members = _safe_members(archive, allowed)
            if not members:
                raise ValueError("ZIP 中没有可用的剧集文件" if kind == "episodes" else "ZIP 中没有 SRT 文件")
            episodes: list[int] = []
            for member in members:
                match = re.search(r"\d+", Path(member.filename).stem)
                if not match:
                    raise ValueError(f"文件名无法识别集号：{member.filename}")
                episodes.append(int(match.group()))
            if len(set(episodes)) != len(episodes):
                raise ValueError("ZIP 中存在重复集号")
            extract_dir = folder / "files"
            if extract_dir.exists():
                shutil.rmtree(extract_dir)
            extract_dir.mkdir(parents=True)
            for member in members:
                target = extract_dir / Path(member.filename).name
                with archive.open(member) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
    except zipfile.BadZipFile as exc:
        archive_path.unlink(missing_ok=True)
        raise ValueError("上传文件不是有效 ZIP") from exc
    ensure_schema()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM dw_uploads WHERE project_id=%s AND kind=%s", (project_id, kind))
            cur.execute(
                "INSERT INTO dw_uploads(project_id,kind,original_name,stored_path,file_size,item_count,detail_json) VALUES(%s,%s,%s,%s,%s,%s,%s)",
                (project_id, kind, filename, str(archive_path), len(raw), len(members), json.dumps({"episodes": sorted(episodes)})),
            )
            if kind == "episodes":
                cur.execute("UPDATE dw_projects SET episode_count=%s,status='episodes_uploaded',progress=30 WHERE id=%s", (len(members), project_id))
            else:
                cur.execute("UPDATE dw_projects SET subtitle_status='uploaded',status='materials_ready',progress=55 WHERE id=%s", (project_id,))
    return get_project(project_id)


def queue_subtitle_generation(project_id: int) -> dict[str, Any]:
    project = get_project(project_id)
    if not project.get("episode_count"):
        raise ValueError("请先上传剧集 ZIP")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE dw_projects SET subtitle_status='generating',status='episodes_uploaded',progress=40 WHERE id=%s", (project_id,))
    return get_project(project_id)


def libraries() -> list[dict[str, Any]]:
    items = _rows("SELECT * FROM dw_rule_libraries ORDER BY slot_no")
    for item in items:
        item["rules"] = _rows("SELECT intensity,hook_keywords,breakpoint_keywords FROM dw_rules WHERE library_id=%s ORDER BY intensity DESC", (item["id"],))
    return items


def update_library(library_id: int, name: str, rules: list[dict[str, Any]], user_id: int) -> dict[str, Any]:
    ensure_schema()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE dw_rule_libraries SET name=%s WHERE id=%s", (name.strip() or "未命名规则库", library_id))
            for rule in rules:
                intensity = int(rule["intensity"])
                if intensity not in range(1, 6):
                    raise ValueError("规则强度必须为 1-5")
                cur.execute(
                    "UPDATE dw_rules SET hook_keywords=%s,breakpoint_keywords=%s,updated_by=%s WHERE library_id=%s AND intensity=%s",
                    (rule.get("hook_keywords", ""), rule.get("breakpoint_keywords", ""), user_id, library_id, intensity),
                )
    return next(item for item in libraries() if int(item["id"]) == library_id)


def create_job(project_id: int, library_id: int, size: str, count: int, user_id: int) -> dict[str, Any]:
    project = get_project(project_id)
    if project.get("status") not in {"materials_ready", "editing", "completed"}:
        raise ValueError("请先完成剧集与字幕准备")
    if size not in {"9:16", "16:9", "1:1", "4:5"}:
        raise ValueError("不支持的素材尺寸")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO dw_edit_jobs(project_id,rule_library_id,material_size,material_count,status,progress,message,created_by) VALUES(%s,%s,%s,%s,'queued',0,%s,%s)",
                (project_id, library_id, size, max(1, min(int(count), 200)), "配置已冻结，等待绑定自动剪辑工具接口", user_id),
            )
            job_id = cur.lastrowid
            cur.execute("UPDATE dw_projects SET status='editing',progress=65 WHERE id=%s", (project_id,))
    return _rows("SELECT * FROM dw_edit_jobs WHERE id=%s", (job_id,))[0]


def outputs(project_id: int | None = None) -> list[dict[str, Any]]:
    sql = "SELECT o.*,p.project_name,p.drama_name FROM dw_outputs o JOIN dw_projects p ON p.id=o.project_id"
    params: tuple[Any, ...] = ()
    if project_id:
        sql += " WHERE o.project_id=%s"
        params = (project_id,)
    return _rows(sql + " ORDER BY o.created_at DESC", params)
