"""Read-only queries against the centrally maintained XMP video catalog.

No schema creation, automatic synchronization or XMP API calls happen here.
Intended for already-approved tools.xmp-creative users on any EVA client.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from fastapi import HTTPException

from backend.db import db_conn


FIELDS = ("material_key", "local_id", "material_id", "name", "designer", "tags",
          "folder_id", "folder_name", "video_url", "media_ref_kind",
          "created_time", "updated_time", "snapshot_at")


def validate_dates(start_date: str, end_date: str) -> tuple[str, str]:
    try:
        begin, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
    except ValueError as exc:
        raise HTTPException(422, "日期应使用 YYYY-MM-DD") from exc
    if end < begin or (end - begin).days > 90:
        raise HTTPException(422, "日期范围不能倒置或超过90天")
    return start_date, end_date


def _rows(sql: str, params: tuple[Any, ...] = (), *, one: bool = False):
    """Read-only transaction; never writes to a shared production database."""
    try:
        with db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute(sql, params)
                result = cur.fetchone() if one else cur.fetchall()
                return result if one else list(result)
    except Exception as exc:
        # Fail closed on an absent central index; never silently crawl XMP.
        if getattr(exc, "args", [None])[0] in (1146, 1142):
            raise HTTPException(503, "中央素材库尚未准备就绪，请联系维护人员") from exc
        raise


def _where(start_date: str, end_date: str, folder_id: int | None,
           designer: str, tag: str, query: str, folder_query: str = "") -> tuple[str, list[Any]]:
    validate_dates(start_date, end_date)
    parts = ["folder_type = 2", "material_type = 'video'", "is_deleted = 0",
             "created_time >= %s", "created_time < DATE_ADD(%s, INTERVAL 1 DAY)"]
    values: list[Any] = [start_date, end_date]
    if folder_id is not None:
        # Selecting an exact folder ID takes precedence over name keyword.
        parts.append("folder_id = %s")
        values.append(folder_id)
    elif folder_query.strip():
        # Search all matching folders, not only the top 300 dropdown choices.
        # Never confuse text entered into the folder field with a completed selection.
        parts.append("(INSTR(LOWER(COALESCE(folder_name,'')), LOWER(%s)) > 0 "
                     "OR CAST(folder_id AS CHAR) = %s)")
        values.extend((folder_query.strip(), folder_query.strip()))
    for column, value in (("designer", designer), ("tags", tag)):
        if value.strip():
            parts.append(f"INSTR(LOWER({column}), LOWER(%s)) > 0")
            values.append(value.strip())
    if query.strip():
        parts.append("(INSTR(LOWER(name), LOWER(%s)) > 0 OR local_id = %s)")
        values.extend((query.strip(), query.strip()))
    return " AND ".join(parts), values


def list_items(*, start_date: str, end_date: str, folder_id: int | None = None,
               designer: str = "", tag: str = "", query: str = "",
               folder_query: str = "", page: int = 1, page_size: int = 50) -> dict[str, Any]:
    if page < 1 or not 1 <= page_size <= 100:
        raise HTTPException(422, "页数或每页数量无效")
    where, values = _where(start_date, end_date, folder_id, designer, tag, query, folder_query)
    count = _rows(f"SELECT COUNT(*) AS total FROM xc_material_catalog WHERE {where}",
                  tuple(values), one=True)
    total = int(count["total"])
    projection = ", ".join(FIELDS)
    items = _rows(
        f"SELECT {projection} FROM xc_material_catalog WHERE {where} "
        "ORDER BY created_time DESC, material_key LIMIT %s OFFSET %s",
        tuple(values + [page_size, (page - 1) * page_size]))
    for item in items:
        for field in ("created_time", "updated_time", "snapshot_at"):
            if isinstance(item.get(field), (datetime, date)):
                item[field] = item[field].isoformat(sep=" ") if isinstance(item[field], datetime) else str(item[field])
    return {"ok": True, "items": items, "total": total, "page": page,
            "page_size": page_size, "pages": (total + page_size - 1) // page_size}


def iter_export_batches(*, start_date: str, end_date: str, folder_id: int | None = None,
                        designer: str = "", tag: str = "", query: str = "",
                        folder_query: str = "", batch_size: int = 500):
    """Stream the *complete* filtered catalog from one read-only MySQL query.

    Unlike repeated list_items pages, this does not run COUNT for every page,
    has bounded Python memory use, and retains stable ordering while exporting
    large result sets. The permission check and export size guard live in the
    route before this iterator is consumed.
    """
    from pymysql.cursors import SSDictCursor

    if not 1 <= batch_size <= 1000:
        raise ValueError("Invalid export batch size")
    where, params = _where(start_date, end_date, folder_id, designer, tag, query, folder_query)
    cols = ("local_id", "name", "folder_name", "folder_id",
            "designer", "tags", "created_time", "video_url")
    sql = (
        f"SELECT {', '.join(cols)} FROM xc_material_catalog WHERE {where} "
        "ORDER BY created_time DESC, material_key"
    )
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
        with conn.cursor(SSDictCursor) as cur:
            cur.execute(sql, tuple(params))
            while True:
                batch = cur.fetchmany(batch_size)
                if not batch:
                    break
                yield batch


def list_folders(query: str = "") -> dict[str, Any]:
    where = "folder_type = 2 AND material_type = 'video' AND is_deleted = 0 AND folder_id IS NOT NULL"
    params: list[Any] = []
    if query.strip():
        where += " AND (INSTR(LOWER(folder_name),LOWER(%s))>0 OR CAST(folder_id AS CHAR)=%s)"
        params.extend((query.strip(), query.strip()))
    data = _rows(
        "SELECT folder_id, MAX(folder_name) AS folder_name, COUNT(*) AS material_count "
        f"FROM xc_material_catalog WHERE {where} GROUP BY folder_id "
        "ORDER BY material_count DESC, folder_id LIMIT 300", tuple(params))
    return {"ok": True, "items": data, "count": len(data), "limited": len(data) == 300}


def stats() -> dict[str, Any]:
    row = _rows(
        "SELECT COUNT(*) AS total, MAX(snapshot_at) AS last_snapshot_at "
        "FROM xc_material_catalog WHERE folder_type = 2 AND material_type = 'video' "
        "AND is_deleted = 0", one=True) or {}
    stamp = row.get("last_snapshot_at")
    return {"ok": True, "total": int(row.get("total", 0)),
            "last_snapshot_at": stamp.isoformat(sep=" ") if isinstance(stamp, datetime) else str(stamp or "")}


def lookup_by_local_ids(local_ids: list[str]) -> dict[str, Any]:
    """Read the central catalog by *real* Local ID, no date/window restrictions.

    The index is a candidate source, never proof of official XMP identity,
    video reachability, or completed review. Conflicted IDs are ambiguous.
    """
    if not local_ids or len(local_ids) > 100 or any(
        not (v.isascii() and v.isdecimal() and 1 <= len(v) <= 20 and int(v) > 0)
        for v in local_ids
    ):
        raise HTTPException(422, "一次查询1～100个有效的正整数 Local ID")
    ids = list(dict.fromkeys(local_ids))
    marks = ",".join(["%s"] * len(ids))
    records = _rows(
        f"SELECT {', '.join(FIELDS)} FROM xc_material_catalog "
        f"WHERE folder_type=2 AND material_type='video' AND is_deleted=0 "
        f"AND local_id IN ({marks}) ORDER BY updated_time DESC LIMIT 201",
        tuple(ids))
    by_id: dict[str, list[dict[str, Any]]] = {lid: [] for lid in ids}
    for row in records:
        lid = str(row.get("local_id", ""))
        if lid in by_id:
            by_id[lid].append(row)
    found, ambiguous, missing = [], [], []
    for lid in ids:
        group = by_id[lid]
        if not group:
            missing.append(lid)
        elif len(group) != 1:
            ambiguous.append(lid)
        else:
            row = group[0]
            found.append({
                "local_id": lid,
                "original_filename": row.get("name") or "",
                "video_url": row.get("video_url") or "",
                "folder_name": row.get("folder_name") or "",
                "folder_id": row.get("folder_id"),
                "metadata_source": "central_catalog",
                "identity_verified": False,
            })
    return {"ok": True, "items": found, "not_found": missing,
            "ambiguous": ambiguous, "source": "central_catalog"}
