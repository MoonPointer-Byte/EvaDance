"""宣传片精彩集锦 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import json

from backend.plugins.automation_promo_highlight import service as svc

router = APIRouter()


class HighlightsBody(BaseModel):
    highlights: list[dict[str, Any]] = Field(default_factory=list)


class ConfirmBody(BaseModel):
    highlights: list[dict[str, Any]] | None = None


class PlanBody(BaseModel):
    plan: dict[str, Any] = Field(default_factory=dict)


@router.on_event("startup")
def _startup() -> None:
    try:
        svc.ensure_dirs()
        svc._ensure_tables()
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def meta() -> dict[str, Any]:
    return svc.meta()


@router.get("/jobs")
def jobs(limit: int = 30) -> dict[str, Any]:
    return {"ok": True, "items": svc.list_jobs(limit=limit)}


@router.get("/jobs/{job_id}")
def job_detail(job_id: str) -> dict[str, Any]:
    try:
        return svc.get_job(job_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/jobs")
async def create_job(
    file: UploadFile = File(...),
    title: str = Form(default=""),
    target_duration: float = Form(default=30),
    width: int = Form(default=1080),
    height: int = Form(default=1920),
    title_text: str = Form(default=""),
    auto_confirm: bool = Form(default=False),
    route: str = Form(default="rules"),
    quality: str = Form(default="standard"),
    pipeline: str = Form(default="rules"),
    user_brief: str = Form(default=""),
    use_asr: bool | None = Form(default=None),
    use_scene: bool | None = Form(default=None),
    use_vision: bool | None = Form(default=None),
    bgm: UploadFile | None = File(default=None),
    bgm_volume: float = Form(default=0.35),
) -> dict[str, Any]:
    try:
        return await svc.create_job_from_upload(
            file,
            title=title,
            target_duration=target_duration,
            width=width,
            height=height,
            title_text=title_text,
            auto_confirm=auto_confirm,
            route=route,
            quality=quality,
            pipeline=pipeline,
            user_brief=user_brief,
            use_asr=use_asr,
            use_scene=use_scene,
            use_vision=use_vision,
            bgm=bgm,
            bgm_volume=bgm_volume,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ReanalyzeBody(BaseModel):
    use_asr: bool | None = None
    use_scene: bool | None = None
    use_vision: bool | None = None


@router.post("/jobs/{job_id}/reanalyze")
def reanalyze(job_id: str, body: ReanalyzeBody = ReanalyzeBody()) -> dict[str, Any]:
    try:
        return svc.reanalyze_job(
            job_id,
            use_asr=body.use_asr,
            use_scene=body.use_scene,
            use_vision=body.use_vision,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/bgm")
async def upload_bgm(
    job_id: str,
    file: UploadFile = File(...),
    volume: float = Form(default=0.35),
) -> dict[str, Any]:
    try:
        return await svc.attach_bgm(job_id, file, volume=volume)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs/{job_id}/brief")
def job_brief(job_id: str) -> dict[str, Any]:
    try:
        return svc.get_brief(job_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/plan")
def apply_plan(job_id: str, body: PlanBody) -> dict[str, Any]:
    try:
        return svc.apply_plan(job_id, body.plan or {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/agent-plan")
def agent_plan(job_id: str) -> dict[str, Any]:
    try:
        return svc.suggest_agent_plan(job_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/jobs/{job_id}/highlights")
def put_highlights(job_id: str, body: HighlightsBody) -> dict[str, Any]:
    try:
        return svc.update_highlights(job_id, body.highlights)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/confirm")
def confirm(job_id: str, body: ConfirmBody = ConfirmBody()) -> dict[str, Any]:
    try:
        return svc.confirm_and_render(job_id, highlights=body.highlights)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/jobs/{job_id}")
def remove_job(job_id: str) -> dict[str, Any]:
    try:
        return svc.delete_job(job_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/plan-file")
async def upload_plan_file(
    job_id: str,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """上传规则文件（JSON / CSV / 文本时间段 / SRT / VTT），跳过自动分析直接待确认。"""
    try:
        raw_bytes = await file.read()
        text = raw_bytes.decode("utf-8-sig")
        name = getattr(file, "filename", None) or "plan.txt"
        # JSON 则解析成对象；其它格式把原文交给解析器
        payload: Any = text
        lower = name.lower()
        if lower.endswith(".json") or text.lstrip()[:1] in "[{":
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                payload = text
        return svc.apply_plan_file(job_id, payload, filename=name)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs/{job_id}/file")
def stream_export(job_id: str):
    try:
        job = svc.get_job(job_id)
        path = job.get("export_path") or ""
        from pathlib import Path

        p = Path(str(path))
        if not p.is_file():
            raise RuntimeError("成片文件不存在")
        # 带 cache-bust 查询时仍返回同一文件；禁缓存避免预览吃到旧静音成片
        resp = FileResponse(
            path=str(p),
            filename=p.name,
            media_type="video/mp4",
            content_disposition_type="inline",
        )
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        resp.headers["Accept-Ranges"] = "bytes"
        return resp
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc
