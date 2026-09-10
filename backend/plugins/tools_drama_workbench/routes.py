from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.plugins.tools_drama_workbench import service as svc

router = APIRouter()


class ProjectCreate(BaseModel):
    drama_id: str = Field(min_length=1, max_length=64)
    drama_name: str = Field(min_length=1, max_length=255)
    asset_code: str = Field(min_length=1, max_length=64)


class RuleItem(BaseModel):
    intensity: int
    hook_keywords: str = ""
    breakpoint_keywords: str = ""


class LibraryPatch(BaseModel):
    name: str
    rules: list[RuleItem]


class JobCreate(BaseModel):
    project_id: int
    rule_library_id: int
    material_size: str
    material_count: int = Field(ge=1, le=200)


def _user(request: Request) -> dict[str, Any]:
    return request.state.user


@router.get("/projects")
def projects(keyword: str = ""):
    return {"items": svc.list_projects(keyword)}


@router.post("/projects")
def create_project(body: ProjectCreate, request: Request):
    try:
        return {"project": svc.create_project(body.model_dump(), _user(request))}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/projects/{project_id}")
def project(project_id: int):
    try:
        return {"project": svc.get_project(project_id)}
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/projects/{project_id}/resource-manifest",
    summary="读取项目资源清单",
    description="返回剧集、字幕、剪辑配置和规则库的标准化只读清单，供其他工具判断是否可流转；不会执行流转。",
)
def project_resource_manifest(project_id: int):
    try:
        return svc.resource_manifest(project_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/projects/{project_id}/resources/{filename}")
def project_resource_file(project_id: int, filename: str):
    """预览项目内已解压的视频资源；文件名必须来自该项目资源清单。"""
    try:
        manifest = svc.resource_manifest(project_id, include_internal_paths=True)
        item = next(
            resource for resource in manifest["resources"]
            if resource["kind"] == "episode" and resource["filename"] == filename
        )
        return FileResponse(item["internal_path"], filename=item["filename"], media_type="video/mp4")
    except (StopIteration, KeyError):
        raise HTTPException(status_code=404, detail="项目视频资源不存在")
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/projects/{project_id}/upload")
async def upload(project_id: int, kind: str = Form(...), file: UploadFile = File(...)):
    try:
        return {"project": svc.save_zip(project_id, kind, file.filename or "upload.zip", await file.read())}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/generate-subtitles")
def generate_subtitles(project_id: int):
    try:
        return {"project": svc.queue_subtitle_generation(project_id)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/rule-libraries")
def rule_libraries():
    return {"items": svc.libraries(), "priority": [5, 4, 3, 2, 1]}


@router.put("/rule-libraries/{library_id}")
def patch_library(library_id: int, body: LibraryPatch, request: Request):
    try:
        return {"library": svc.update_library(library_id, body.name, [r.model_dump() for r in body.rules], int(_user(request)["id"]))}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/edit-jobs")
def create_edit_job(body: JobCreate, request: Request):
    try:
        return {"job": svc.create_job(body.project_id, body.rule_library_id, body.material_size, body.material_count, int(_user(request)["id"]))}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/outputs")
def list_outputs(project_id: int | None = None):
    return {"items": svc.outputs(project_id)}
