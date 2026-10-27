"""Approved XMP users may query the shared index; no administrator-only UI split."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from . import catalog_read

router = APIRouter()


def _allowed(request: Request) -> None:
    from .materials import check_user
    check_user(getattr(request.state, "user", None))


def _defaults(start_date: str | None, end_date: str | None) -> tuple[str, str]:
    return start_date or str(date.today() - timedelta(days=6)), end_date or str(date.today())


@router.get("/catalog/stats")
def stats(request: Request):
    _allowed(request)
    return catalog_read.stats()


@router.get("/catalog/folders")
def folders(request: Request, query: str = ""):
    _allowed(request)
    return catalog_read.list_folders(query[:120])


@router.get("/catalog/resolve")
def resolve_ids(request: Request, local_ids: str = Query(..., min_length=1, max_length=2100)):
    """Read-only Local ID resolver; does not call XMP or authorize an audit."""
    _allowed(request)
    values = [s.strip() for s in local_ids.split(",") if s.strip()]
    return catalog_read.lookup_by_local_ids(values)


@router.get("/catalog/items")
def items(request: Request, start_date: str | None = None, end_date: str | None = None,
          folder_id: int | None = None, designer: str = "", tag: str = "",
          query: str = "", folder_query: str = "", page: int = Query(1, ge=1),
          page_size: int = Query(50, ge=1, le=100)) -> dict[str, Any]:
    _allowed(request)
    a, b = _defaults(start_date, end_date)
    return catalog_read.list_items(
        start_date=a, end_date=b, folder_id=folder_id,
        designer=designer[:120], tag=tag[:120], query=query[:120],
        folder_query=folder_query[:120], page=page, page_size=page_size)


def _safe_csv(v: Any) -> str:
    s = str(v if v is not None else "")
    return "'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s


@router.get("/catalog/export.csv")
def export_csv(request: Request, start_date: str | None = None,
               end_date: str | None = None, folder_id: int | None = None,
               designer: str = "", tag: str = "", query: str = "",
               folder_query: str = ""):
    _allowed(request)
    a, b = _defaults(start_date, end_date)
    columns = ("local_id", "name", "folder_name", "folder_id", "designer",
               "tags", "created_time", "video_url")
    # Fail explicitly rather than silently truncating a large export.
    check = catalog_read.list_items(start_date=a, end_date=b, folder_id=folder_id,
                                    designer=designer[:120], tag=tag[:120],
                                    query=query[:120], folder_query=folder_query[:120],
                                    page=1, page_size=1)
    if check["total"] > 5000:
        raise HTTPException(422, "单次最多导出5000条，请缩小日期范围或指定文件夹")
    def generate():
        yield "\ufeff"
        for page in range(1, 51):
            result = catalog_read.list_items(start_date=a, end_date=b,
                                             folder_id=folder_id, designer=designer[:120],
                                             tag=tag[:120], query=query[:120],
                                             folder_query=folder_query[:120], page=page, page_size=100)
            buf = io.StringIO()
            writer = csv.writer(buf)
            if page == 1:
                writer.writerow(("Local ID", "素材名称", "文件夹", "folder_id",
                                 "设计师", "标签", "创建日期", "视频链接"))
            for item in result["items"]:
                writer.writerow([_safe_csv(item.get(k)) for k in columns])
            yield buf.getvalue()
            if page >= result["pages"]:
                break
    return StreamingResponse(generate(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition":'attachment; filename="xmp-catalog.csv"'})
