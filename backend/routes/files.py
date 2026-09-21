"""文件管理 API 路由"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from backend.assignment_agent.session_storage import (
    delete_session_folder,
    get_data_root,
    list_assignment_sessions,
)
from backend.auth.resource_isolation import (
    is_video_review_report_path,
    user_can_access_video_review_report,
)
from backend.paths import CONFIG_PATH, PROJECT_ROOT
from backend.integrations.satori_scraper.config_manager import load_config
from backend.integrations.satori_scraper.file_manager import delete_output_file

router = APIRouter()


def _data_root() -> str:
    config = load_config(CONFIG_PATH)
    root = get_data_root(config.get("assignment", {}))
    path = Path(root)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return str(path)


@router.get("/assignments")
def list_assignment_files():
    return list_assignment_sessions(_data_root())


@router.delete("/{file_path:path}")
def delete_file(file_path: str):
    path = Path(file_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    if delete_output_file(path):
        return {"ok": True}
    raise HTTPException(status_code=404, detail="文件不存在")


@router.delete("/folder/{source}/{folder_name}")
def delete_folder(source: str, folder_name: str):
    count = delete_session_folder(_data_root(), folder_name)
    if count == 0:
        raise HTTPException(status_code=404, detail="文件夹不存在")
    return {"deleted": count}


@router.get("/download/{file_path:path}")
def download_file(file_path: str, request: Request):
    path = Path(file_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    if not path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    if is_video_review_report_path(path):
        user = getattr(request.state, "user", None) or None
        if not user_can_access_video_review_report(user, path=path, name=path.name):
            raise HTTPException(status_code=403, detail="无权下载该资源文件")
    return FileResponse(path, filename=path.name)
