"""内嵌式视频剪辑 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.plugins.tools_video_edit import service as svc

router = APIRouter()


class CreateProjectBody(BaseModel):
    title: str = "未命名工程"
    width: int = 1080
    height: int = 1920
    fps: int = 25


class UpdateProjectBody(BaseModel):
    title: str | None = None
    fps: int | None = None
    width: int | None = None
    height: int | None = None
    video_track: list[dict[str, Any]] | None = None
    audio_track: list[dict[str, Any]] | None = None
    text_track: list[dict[str, Any]] | None = None


class TimelineBody(BaseModel):
    fps: int | None = None
    width: int | None = None
    height: int | None = None
    video_track: list[dict[str, Any]] = Field(default_factory=list)
    audio_track: list[dict[str, Any]] = Field(default_factory=list)
    text_track: list[dict[str, Any]] = Field(default_factory=list)


class RenderBody(BaseModel):
    project_id: str


class StopBody(BaseModel):
    job_id: str | None = None


class ImportDramaResourcesBody(BaseModel):
    drama_project_id: int
    filenames: list[str] = Field(min_length=1)


class OpenDramaProjectBody(BaseModel):
    title: str
    width: int = 1080
    height: int = 1920


@router.on_event("startup")
def _startup() -> None:
    try:
        svc.ensure_project_dirs()
        svc._ensure_tables()
        svc.ensure_stock_bgm()
        svc.reap_stale_running_jobs()
    except Exception:  # noqa: BLE001
        pass


@router.get("/meta")
def meta() -> dict[str, Any]:
    return svc.meta()


@router.get("/stock-bgm")
def stock_bgm() -> dict[str, Any]:
    try:
        return {"ok": True, "items": svc.list_stock_bgm()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/transitions")
def transitions() -> dict[str, Any]:
    return {
        "ok": True,
        "items": sorted(svc.TRANSITION_TYPES - {"none"}),
        "note": (
            "每段可设开头 transition+transition_dur，以及结尾 outro+outro_dur。"
            "接缝优先用上一段 outro，否则用下一段 transition；首段开头/末段结尾可用 fadeblack/fadewhite。"
        ),
    }


@router.get("/projects")
def projects(limit: int = 30) -> dict[str, Any]:
    return {"ok": True, "items": svc.list_projects(limit=limit)}


@router.post("/projects")
def create_project(body: CreateProjectBody) -> dict[str, Any]:
    try:
        return svc.create_project(body.title, width=body.width, height=body.height, fps=body.fps)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/projects/{project_id}")
def get_project(project_id: str) -> dict[str, Any]:
    try:
        return svc.get_project(project_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/projects/{project_id}")
def patch_project(project_id: str, body: UpdateProjectBody) -> dict[str, Any]:
    try:
        data = body.model_dump(exclude_none=True)
        title = data.pop("title", None)
        timeline = data or None
        return svc.update_project(project_id, title=title, timeline=timeline)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/projects/{project_id}")
def remove_project(project_id: str) -> dict[str, Any]:
    try:
        return svc.delete_project(project_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/projects/{project_id}/timeline")
def put_timeline(project_id: str, body: TimelineBody) -> dict[str, Any]:
    try:
        return svc.set_timeline(project_id, body.model_dump())
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/upload")
async def upload(
    file: UploadFile = File(...),
    project_id: str = Form(default=""),
    kind: str = Form(default=""),
) -> dict[str, Any]:
    try:
        return await svc.save_uploaded_asset(file, project_id=project_id, kind_hint=kind)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/drama-projects")
def drama_projects() -> dict[str, Any]:
    from backend.plugins.tools_drama_workbench import service as drama_svc

    items = []
    for project in drama_svc.list_projects():
        manifest = drama_svc.resource_manifest(int(project["id"]))
        items.append({**manifest["project"], "resources": manifest["resources"]})
    return {"ok": True, "items": items}


@router.post("/drama-projects/{drama_project_id}/open")
def open_drama_project(drama_project_id: int, body: OpenDramaProjectBody) -> dict[str, Any]:
    from backend.plugins.tools_drama_workbench import service as drama_svc
    try:
        drama_svc.get_project(drama_project_id)
        return svc.get_or_create_drama_project(drama_project_id, body.title, width=body.width, height=body.height)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/import-drama-resources")
def import_drama_resources(project_id: str, body: ImportDramaResourcesBody) -> dict[str, Any]:
    from pathlib import Path
    from backend.plugins.tools_drama_workbench import service as drama_svc

    try:
        svc.get_project(project_id)
        manifest = drama_svc.resource_manifest(body.drama_project_id, include_internal_paths=True)
        available = {item["filename"]: item for item in manifest["resources"] if item["kind"] == "episode"}
        missing = [name for name in body.filenames if name not in available]
        if missing:
            raise ValueError(f"项目资源不存在：{', '.join(missing)}")
        imported = [
            svc.register_file_asset(Path(available[name]["internal_path"]), project_id=project_id, filename=name, kind_hint="video")
            for name in dict.fromkeys(body.filenames)
        ]
        return {"ok": True, "items": imported, "project": svc.get_project(project_id)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/assets/{asset_id}/file")
def asset_file(asset_id: str):
    try:
        row = svc._asset_row(asset_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    from pathlib import Path

    p = Path(str(row.get("path") or ""))
    kind = str(row.get("kind") or "video")
    media = "audio/mpeg" if kind == "audio" else "video/mp4"
    return FileResponse(path=str(p), filename=p.name, media_type=media)


@router.get("/assets/{asset_id}/frame")
def asset_frame(asset_id: str, t: float = 0.0, w: int = 160):
    """时间线胶片 / 素材封面：返回 JPEG 帧。"""
    try:
        path = svc.extract_frame_jpeg(asset_id, t, width=w)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path=str(path),
        filename=path.name,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/assets")
def assets(project_id: str = "", limit: int = 100) -> dict[str, Any]:
    return {"ok": True, "items": svc.list_assets(project_id=project_id, limit=limit)}


@router.delete("/assets/{asset_id}")
def delete_asset(asset_id: str, project_id: str = ""):
    try:
        return svc.delete_asset(asset_id, project_id=project_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/render")
def render(body: RenderBody) -> dict[str, Any]:
    try:
        return svc.start_render(body.project_id.strip())
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stop")
def stop(body: StopBody = StopBody()) -> dict[str, Any]:
    return svc.stop_job(job_id=body.job_id)


@router.get("/jobs")
def jobs(limit: int = 30) -> dict[str, Any]:
    return {"ok": True, "items": svc.list_jobs(limit=limit)}


@router.get("/jobs/{job_id}")
def job_detail(job_id: str) -> dict[str, Any]:
    try:
        return svc.get_job(job_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/jobs/{job_id}/file")
def stream_export(job_id: str):
    """成片在线预览（inline），与 download 共用文件。"""
    try:
        path = svc.export_download_path(job_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path=str(path),
        filename=path.name,
        media_type="video/mp4",
        content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=60"},
    )


@router.get("/jobs/{job_id}/download")
def download_export(job_id: str):
    try:
        path = svc.export_download_path(job_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path=str(path),
        filename=path.name,
        media_type="video/mp4",
        content_disposition_type="attachment",
    )
