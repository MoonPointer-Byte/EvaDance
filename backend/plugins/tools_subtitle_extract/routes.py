"""字幕提取 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from backend.plugins.tools_subtitle_extract import service as svc

router = APIRouter()


class SettingsPatch(BaseModel):
    asr_provider: str | None = None
    asr_api_base: str | None = None
    asr_api_key: str | None = None
    asr_model: str | None = None
    default_language: str | None = None
    output_formats: str | None = None


class JobRequest(BaseModel):
    job_id: str = Field(..., min_length=1)


@router.on_event("startup")
def _startup() -> None:
    try:
        svc.ensure_se_settings()
        n = svc.reap_stale_running_jobs()
        if n:
            pass  # leftover running jobs cleaned
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def meta() -> dict[str, Any]:
    settings = svc.get_se_settings_public()
    return {
        "ok": True,
        "feature": "subtitle-extract",
        "jobs": svc.list_jobs(limit=20),
        **{k: v for k, v in settings.items() if k != "ok"},
    }


@router.get("/settings")
def get_settings() -> dict[str, Any]:
    return svc.get_se_settings_public()


@router.patch("/settings")
def patch_settings(body: SettingsPatch) -> dict[str, Any]:
    try:
        item = svc.update_se_settings(
            asr_provider=body.asr_provider,
            asr_api_base=body.asr_api_base,
            asr_api_key=body.asr_api_key,
            asr_model=body.asr_model,
            default_language=body.default_language,
            output_formats=body.output_formats,
        )
        return {"ok": True, **item}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs")
def jobs(limit: int = 30) -> dict[str, Any]:
    return {"ok": True, "items": svc.list_jobs(limit=limit)}


@router.get("/jobs/{job_id}")
def job_detail(job_id: str) -> dict[str, Any]:
    try:
        return svc.get_job(job_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/transcribe")
async def transcribe(
    file: UploadFile = File(...),
    language: str | None = Form(default=None),
) -> dict[str, Any]:
    try:
        raw = await file.read()
        return svc.transcribe_bytes(
            raw,
            filename=file.filename or "upload.bin",
            language=language,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
