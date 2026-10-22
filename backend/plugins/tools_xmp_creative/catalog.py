"""Central, permission-gated XMP material catalog backed by shared MySQL.

Reads never invoke XMP Open API, write to the database, or create tables.
Only the appointed synchronization host runs the separate import tool.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta
from typing import Any

from backend.db import db_conn

_TABLE = "xc_material_catalog"
_COLUMNS = ("material_key", "folder_type", "material_id", "local_id", "name",
            "folder_id", "folder_name", "designer", "tags", "video_url",
            "media_ref_kind", "material_type", "created_time", "updated_time",
            "is_deleted", "snapshot_at")
_PAGE_MAX = 500


class CatalogUnavailable(RuntimeError):
    """Raised if the dedicated material catalog has not been provisioned."""


def _date_range(start_date: str, end_date: str) -> tuple[date, date]:
    try:
        start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
    except (TypeError, ValueError) as exc:
        raise ValueError("日期必须为 YYYY-MM-DD") from exc
    if end < start:
        raise ValueError("开始日期不能晚于结束日期")
    if end > date.today() + timedelta(days=1):
        raise ValueError("不能查询未来超过一天的日期")
    if (end - start).days > 366:
        raise ValueError("单次查询请不超过367天；可分段查询")
    return start, end


def _folder_id(value: int | str | None) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        fid = int(value)
    except (ValueError, TypeError) as exc:
        raise ValueError("文件夹 ID 必须为正整数") from exc
    if not 0 < fid < 2**63:
        raise ValueError("文件夹 ID 必须为正整数")
    return fid


def _query(sql: str, params: tuple[Any, ...] = (), *, one: bool = False):
    try:
        with db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return (dict(cur.fetchone() or {}) if one
                        else [dict(x) for x in (cur.fetchall() or [])])
    except Exception as exc:
        # Do not leak DB host, account or SQL details to ordinary users.
        raise CatalogUnavailable("中央素材索引暂不可用，请联系管理员检查索引部署和数据库连接") from exc


def _where(start_date: str, end_date: str, folder_id: int | None,
           query: str = "") -> tuple[str, tuple[Any, ...]]:
    start, end = _date_range(start_date, end_date)
    fid = _folder_id(folder_id)
    terms = ["folder_type = 2", "material_type = 'video'", "is_deleted = 0",
             "created_time >= %s", "created_time < %s"]
    params: list[Any] = [start.isoformat(), (end + timedelta(days=1)).isoformat()]
    if fid is not None:
        terms.append("folder_id = %s")
        params.append(fid)
    needle = query.strip()
    if len(needle) > 100:
        raise ValueError("搜索关键词过长")
    if needle:
        terms.append("(name LIKE %s OR local_id LIKE %s)")
        escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.extend(("%" + escaped + "%", "%" + escaped + "%"))
    return " AND ".join(terms), tuple(params)


def list_materials(*, start_date: str, end_date: str, folder_id: int | None = None,
                   query: str = "", page: int = 1, page_size: int = 100) -> dict:
    if not 1 <= page <= 1000000 or not 1 <= page_size <= _PAGE_MAX:
        raise ValueError("分页参数无效")
    where, params = _where(start_date, end_date, folder_id, query)
    count = int((_query(f"SELECT COUNT(*) AS total FROM {_TABLE} WHERE {where}", params, one=True)
                 or {}).get("total", 0))
    offset = (page - 1) * page_size
    rows = _query(
        f"SELECT material_id AS id, local_id, name, folder_id, folder_name, "
        "designer, tags, video_url, media_ref_kind, material_type, "
        "DATE_FORMAT(created_time, '%%Y-%%m-%%d %%H:%%i:%%s') AS created_time, "
        f"DATE_FORMAT(updated_time, '%%Y-%%m-%%d %%H:%%i:%%s') AS updated_time "
        f"FROM {_TABLE} WHERE {where} "
        "ORDER BY created_time DESC, material_key DESC LIMIT %s OFFSET %s",
        params + (page_size, offset))
    return dict(ok=True, items=rows, total=count, page=page, page_size=page_size,
                pages=(count + page_size - 1) // page_size,
                source="central_cache", live_xmp_request=False)


def list_folders(query: str = "", limit: int = 300) -> dict:
    needle = query.strip()
    if len(needle) > 100:
        raise ValueError("文件夹搜索关键词过长")
    if not 1 <= limit <= 500:
        raise ValueError("目录数量上限无效")
    params: list[Any] = []
    clause = "folder_type = 2 AND material_type = 'video' AND is_deleted = 0 AND folder_id IS NOT NULL"
    if needle:
        clause += " AND (folder_name LIKE %s OR CAST(folder_id AS CHAR) LIKE %s)"
        escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.extend(("%" + escaped + "%", "%" + escaped + "%"))
    rows = _query(
        f"SELECT folder_id, MAX(folder_name) AS folder_name, COUNT(*) AS material_count "
        f"FROM {_TABLE} WHERE {clause} GROUP BY folder_id "
        "ORDER BY folder_name, folder_id LIMIT %s", tuple(params + [limit + 1]))
    truncated = len(rows) > limit
    rows = rows[:limit]
    return dict(ok=True, items=rows, count=len(rows), truncated=truncated, source="central_cache",
                hint="目录来自中央已同步素材；无需调用 XMP Open API。")


def stats() -> dict:
    result = _query(
        "SELECT COUNT(*) AS total, MAX(snapshot_at) AS last_snapshot_at, "
        "MAX(created_time) AS latest_created_time "
        f"FROM {_TABLE} WHERE folder_type=2 AND material_type='video' AND is_deleted=0", one=True)
    for key in ("last_snapshot_at", "latest_created_time"):
        if result.get(key) is not None:
            result[key] = str(result[key])
    return dict(ok=True, **result, source="central_cache", live_xmp_request=False)


def _dt(value: Any) -> str | None:
    text = str(value or "").strip().replace("T", " ")
    if not text:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
            return date.fromisoformat(text).isoformat() + " 00:00:00"
        return datetime.fromisoformat(text.replace("Z", "+00:00")[:25]).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def normalize(row: dict, *, folder_type: int, snapshot_at: str) -> tuple | None:
    """Create an SQL row from normalized local snapshot data, never an API call."""
    if folder_type != 2:
        return None
    material_type = str(row.get("material_type") or "").lower()
    if material_type not in ("video", "2"):
        return None
    identity = str(row.get("id") or row.get("local_id") or "").strip()
    if not identity:
        return None
    created = _dt(row.get("created_time"))
    if not created:
        return None
    fid = _folder_id(row.get("folder_id"))
    key = hashlib.sha256(f"2:{identity}".encode()).hexdigest()
    return (key, 2, str(row.get("id") or "")[:64], str(row.get("local_id") or "")[:64],
            str(row.get("name") or "")[:512], fid,
            str(row.get("folder_name") or "")[:512],
            str(row.get("designer") or "")[:255], str(row.get("tags") or "")[:512],
            str(row.get("video_url") or "")[:4096],
            str(row.get("media_ref_kind") or "empty")[:32], "video",
            created, _dt(row.get("updated_time")),
            1 if str(row.get("is_deleted") or "0").lower() in ("true", "1") else 0,
            snapshot_at)


def batch_upsert(rows: list[tuple]) -> int:
    """Only invoke from the selected import worker; requires pre-created schema."""
    if not rows:
        return 0
    cols = ", ".join(_COLUMNS)
    vals = ", ".join(["%s"] * len(_COLUMNS))
    updates = ", ".join(
        f"{c}=IF(VALUES(snapshot_at) >= snapshot_at, VALUES({c}), {c})"
        for c in _COLUMNS if c not in ("material_key", "snapshot_at"))
    sql = (f"INSERT INTO {_TABLE} ({cols}) VALUES ({vals}) "
           f"ON DUPLICATE KEY UPDATE {updates}, "
           "snapshot_at=GREATEST(VALUES(snapshot_at),snapshot_at)")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(sql, rows)
    return len(rows)
