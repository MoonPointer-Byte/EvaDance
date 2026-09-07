"""CSV 预览 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from backend.plugins.tools_csv_viewer import service as svc

router = APIRouter()


class SettingsPatch(BaseModel):
    max_preview_rows: int | None = Field(default=None, ge=10, le=2000)
    default_encoding: str | None = None


class PreviewPathRequest(BaseModel):
    path: str
    encoding: str | None = None
    max_rows: int | None = Field(default=None, ge=10, le=2000)


@router.on_event("startup")
def _startup() -> None:
    try:
        svc.ensure_cv_settings()
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def meta() -> dict[str, Any]:
    settings = svc.ensure_cv_settings()
    return {
        "ok": True,
        "feature": "csv-viewer",
        "files": svc.list_data_csvs(limit=30),
        **settings,
    }


@router.get("/settings")
def get_settings() -> dict[str, Any]:
    return svc.get_cv_settings_public()


@router.patch("/settings")
def patch_settings(body: SettingsPatch) -> dict[str, Any]:
    try:
        item = svc.update_cv_settings(
            max_preview_rows=body.max_preview_rows,
            default_encoding=body.default_encoding,
        )
        return {"ok": True, **item}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/files")
def files(limit: int = 40) -> dict[str, Any]:
    return {"ok": True, "items": svc.list_data_csvs(limit=limit)}


@router.post("/preview")
async def preview_upload(
    file: UploadFile = File(...),
    encoding: str | None = Query(default=None),
    max_rows: int | None = Query(default=None, ge=10, le=2000),
) -> dict[str, Any]:
    try:
        raw = await file.read()
        if not raw:
            raise RuntimeError("空文件")
        return svc.preview_bytes(
            raw,
            filename=file.filename or "upload.csv",
            encoding=encoding,
            max_rows=max_rows,
            persist=True,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/preview-path")
def preview_path(body: PreviewPathRequest) -> dict[str, Any]:
    try:
        return svc.preview_path(body.path, encoding=body.encoding, max_rows=body.max_rows)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
