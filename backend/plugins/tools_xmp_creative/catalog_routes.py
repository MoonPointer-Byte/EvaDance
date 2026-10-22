"""Read-only shared XMP material catalog API for ordinary EVA users."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from . import catalog

def check_user(user):
    if not isinstance(user, dict) or user.get("id") is None:
        raise HTTPException(status_code=401, detail="请先登录 EVA")
    if not user.get("is_admin") and "tools.xmp-creative" not in user.get("permissions", []):
        raise HTTPException(status_code=403, detail="没有 XMP 创意视频查询权限")


router = APIRouter()


def require_catalog_reader(request: Request) -> None:
    # All approved XMP-module users may search ALL company folders.
    # The old /crawl and /folders endpoints remain manager-only.
    check_user(getattr(request.state, "user", None))


def catalog_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, catalog.CatalogUnavailable):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=503, detail="中央素材查询服务暂不可用")


@router.get("/catalog/items")
def catalog_items(
    request: Request,
    start_date: str = Query(...),
    end_date: str = Query(...),
    folder_id: int | None = None,
    query: str = "",
    page: int = Query(1, ge=1, le=1000000),
    page_size: int = Query(100, ge=1, le=500),
):
    require_catalog_reader(request)
    try:
        return catalog.list_materials(start_date=start_date, end_date=end_date,
                                      folder_id=folder_id, query=query,
                                      page=page, page_size=page_size)
    except (ValueError, catalog.CatalogUnavailable) as exc:
        raise catalog_error(exc) from exc


@router.get("/catalog/folders")
def catalog_folders(
    request: Request,
    query: str = "",
):
    require_catalog_reader(request)
    try:
        return catalog.list_folders(query)
    except (ValueError, catalog.CatalogUnavailable) as exc:
        raise catalog_error(exc) from exc


@router.get("/catalog/stats")
def catalog_stats(request: Request):
    require_catalog_reader(request)
    try:
        return catalog.stats()
    except catalog.CatalogUnavailable as exc:
        raise catalog_error(exc) from exc


def _safe_csv_value(value: object) -> str:
    text = "" if value is None else str(value)
    # Prevent formula injection if an exported CSV is opened in spreadsheet apps.
    return "'" + text if (text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(("=", "+", "-", "@"))) else text


@router.get("/catalog/export.csv")
def catalog_export(
    request: Request,
    start_date: str = Query(...),
    end_date: str = Query(...),
    folder_id: int | None = None,
    query: str = "",
):
    require_catalog_reader(request)
    try:
        first = catalog.list_materials(start_date=start_date, end_date=end_date,
                                       folder_id=folder_id, query=query,
                                       page=1, page_size=500)
    except (ValueError, catalog.CatalogUnavailable) as exc:
        raise catalog_error(exc) from exc
    if first["total"] > 100000:
        raise HTTPException(status_code=413, detail="超过10万条，请缩小日期或文件夹范围后导出")
    columns = ("id", "local_id", "name", "folder_name", "folder_id",
               "designer", "tags", "media_ref_kind", "video_url",
               "created_time", "updated_time")

    def stream():
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(columns)
        yield "\ufeff" + out.getvalue()
        pages = first["pages"]
        for page in range(1, pages + 1):
            response = first if page == 1 else catalog.list_materials(
                start_date=start_date, end_date=end_date, folder_id=folder_id,
                query=query, page=page, page_size=500)
            for row in response["items"]:
                out.seek(0)
                out.truncate(0)
                writer.writerow([_safe_csv_value(row.get(c)) for c in columns])
                yield out.getvalue()

    return StreamingResponse(
        stream(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=xmp-central-catalog.csv",
                 "Cache-Control": "no-store"})
