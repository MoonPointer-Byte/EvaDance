from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
import secrets
import time
import uuid
from typing import Literal

try:
    from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Request, UploadFile
    from fastapi.responses import FileResponse, JSONResponse, Response
    from fastapi.staticfiles import StaticFiles
    from pydantic import BaseModel, ConfigDict, Field
except ImportError as exc:  # pragma: no cover - exercised only when starting the web server.
    raise RuntimeError(
        "FastAPI backend dependencies are not installed. "
        "Install with: pip install '.[web]'"
    ) from exc

from web.backend.services import (
    ClipNotFoundError,
    ExportNotFoundError,
    ProjectExistsError,
    ProjectNotFoundError,
    ProjectTaskLockedError,
    acquire_project_task_lock,
    adjust_clip_timing,
    add_workbench_rule_library,
    apply_workbench_rule_library,
    apply_runtime_settings,
    create_project,
    batch_set_clip_review,
    build_project_diagnostics_zip,
    build_review_list_csv,
    delete_project,
    delete_workbench_rule_library,
    export_approved_clips,
    finish_project_task_record,
    get_app_settings,
    get_project_review,
    get_project_status,
    get_project_pairing,
    get_rule_library,
    get_workbench_rule_libraries,
    get_workbench_rule_library_options,
    get_review_manifest,
    get_project_tasks,
    list_project_clips,
    list_projects,
    project_task_slot,
    resolve_approved_export_path,
    resolve_clip_path,
    resolve_clip_preview_path,
    resolve_episode_subtitle_path,
    release_project_task_lock,
    request_project_task_pause,
    save_uploaded_file,
    set_clip_review,
    update_llm_settings,
    update_render_preset,
    update_rule_file,
    update_workbench_rule_library,
)
from web.backend.auth import AuthStore
from web.backend.job_store import JobStore, ACTIVE
from web.backend import job_api
from slicer.state import load_state, mark_stage_failed, mark_stage_paused
from web.backend.batch_import import (
    BatchImportError,
    create_batch_job,
    get_batch_job,
    preview_batch_import,
    refresh_baidu_material_index,
    start_batch_job,
)
from web.backend.tasks import TaskPaused, run_full_pipeline_job, run_preprocess_job, run_refresh_clips_job, run_subtitle_job
from web.backend.subtitle_studio import (
    get_review as get_subtitle_review,
    get_subtitle_workspace,
    resolve_artifact as resolve_subtitle_artifact,
    run_asr_job as run_subtitle_asr_job,
    run_burn_job as run_subtitle_burn_job,
    run_correction_job as run_subtitle_correction_job,
    run_preview_job as run_subtitle_preview_job,
    save_manual_cues,
    save_reference,
)


VALID_PROCESS_STAGES = ("preprocess", "subtitle", "full", "refresh_clips")
AUTH_COOKIE_NAME = "drama_slicer_session"
AUTH_SESSION_TTL_SECONDS = 12 * 60 * 60
AUTH_SECRET = os.getenv("WORKBENCH_SESSION_SECRET") or secrets.token_urlsafe(32)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    username: str
    password: str


class UserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    username: str
    password: str
    role: Literal["admin", "user"] = "user"


class UserPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    password: str


class CreateProjectRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    drama_id: str | None = None
    drama_name: str | None = None
    asset_code: str | None = None


class BatchImportRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    drama_ids: list[str] | str
    episode_count_overrides: list[str] = Field(default_factory=list)


class ProcessProjectRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    stage: str = "preprocess"
    force: bool = False
    retry: bool = False
    rule_library_id: str | None = None
    render_limit: int | None = Field(default=None, ge=1)
    min_clip_duration_sec: float | None = Field(default=None, ge=0)
    target_clip_count: int | None = Field(default=None, ge=1)
    hook_usage_limits: dict[str, int] | None = None
    breakpoint_usage_limit: int | None = Field(default=None, ge=1)
    only_auto_pass: bool = False


class ReviewClipRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: Literal["auto_pass", "needs_review", "approved", "rejected"]
    note: str = ""


class BatchReviewRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    clip_ids: list[str]
    status: Literal["auto_pass", "needs_review", "approved", "rejected"]
    note: str = ""


class AdjustClipRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start_delta_ms: int = 0
    end_delta_ms: int = 0
    note: str = ""


class RuleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    patterns: dict


class WorkbenchRuleLibraryRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str = "自定义名称"
    hook: dict = Field(default_factory=dict)
    breakpoint: dict = Field(default_factory=dict)


class WorkbenchRuleLibraryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = "自定义名称"


class LLMSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None
    clear_api_key: bool = False


class RenderPresetRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    selected: str


class SubtitleASRRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    language: str = "zh"
    force: bool = False


class SubtitleReferenceRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = ""


class SubtitleCueEdit(BaseModel):
    model_config = ConfigDict(extra="ignore")

    index: int = Field(ge=1)
    text: str


class SubtitleCueRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    cues: list[SubtitleCueEdit]


class SubtitleRenderRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    font: str = "Hiragino Sans GB"
    font_size: int = Field(default=48, ge=12, le=180)
    style: Literal["box", "outline"] = "box"
    outline: int = Field(default=3, ge=1, le=12)
    margin_v: int = Field(default=120, ge=0, le=2000)


def create_app(
    outputs_root: Path | None = None,
    input_root: Path | None = None,
    auth_db_path: Path | None = None,
    runtime_paths=None,
) -> FastAPI:
    from drama_runtime_config import resolve_drama_runtime_paths

    if runtime_paths is None:
        runtime_paths = resolve_drama_runtime_paths(
            project_root=Path(__file__).resolve().parents[3],
            overrides={
                "output_root": outputs_root,
                "input_root": input_root,
                "auth_db": auth_db_path,
                "job_db": auth_db_path,
            },
        )
    apply_runtime_settings()
    outputs_root = runtime_paths.output_root
    input_root = runtime_paths.input_root
    auth_db_path = runtime_paths.auth_db
    app = FastAPI(title="Drama Slicer API", version="0.1.0")
    static_dir = Path(__file__).resolve().parents[1] / "static"
    auth_store = AuthStore(auth_db_path)
    app.state.auth_store = auth_store
    job_store = JobStore(runtime_paths.job_db)
    app.state.job_store = job_store
    app.state.drama_runtime_paths = runtime_paths

    @app.middleware("http")
    async def disable_workbench_asset_cache(request, call_next):
        if _requires_auth(request.url.path) and not _authenticated_user(request, auth_store):
            return JSONResponse({"detail": "Authentication required"}, status_code=401)
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response

    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=static_dir), name="static")

        @app.get("/")
        def index():
            return FileResponse(static_dir / "index.html", media_type="text/html")

        @app.get("/rules-admin")
        def rules_admin(request: Request):
            _require_local_rule_admin_host(request)
            return FileResponse(static_dir / "rules-admin.html", media_type="text/html")

    @app.get("/api/auth/me")
    def api_auth_me(request: Request):
        user = _authenticated_user(request, auth_store)
        return {
            "authenticated": bool(user),
            "user": user,
            "username": user["username"] if user else None,
            "role": user["role"] if user else None,
        }

    @app.post("/api/auth/login")
    def api_auth_login(payload: LoginRequest):
        username = payload.username.strip()
        password = payload.password
        try:
            user = auth_store.authenticate(username, password)
        except ValueError:
            user = None
        if not user:
            raise HTTPException(status_code=401, detail="Invalid username or password")
        response = JSONResponse(
            {
                "authenticated": True,
                "user": user,
                "username": user["username"],
                "role": user["role"],
            }
        )
        response.set_cookie(
            AUTH_COOKIE_NAME,
            _make_session_cookie(user["username"]),
            max_age=_session_ttl_seconds(),
            httponly=True,
            samesite="lax",
        )
        return response

    @app.post("/api/auth/logout")
    def api_auth_logout():
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(AUTH_COOKIE_NAME)
        return response

    @app.get("/api/users")
    def api_users(request: Request):
        _require_admin(request, auth_store)
        return {"users": auth_store.list_users()}

    @app.post("/api/users")
    def api_create_user(payload: UserCreateRequest, request: Request):
        _require_admin(request, auth_store)
        try:
            return {"user": auth_store.create_user(username=payload.username, password=payload.password, role=payload.role)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.put("/api/users/{username}/password")
    def api_update_user_password(username: str, payload: UserPasswordRequest, request: Request):
        _require_admin(request, auth_store)
        try:
            return {"user": auth_store.update_password(username=username, password=payload.password)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.delete("/api/users/{username}")
    def api_delete_user(username: str, request: Request):
        actor = _require_admin(request, auth_store)
        try:
            return {"user": auth_store.delete_user(username=username, actor_username=actor["username"])}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/projects")
    def api_projects():
        return {"projects": [{**p, **job_api.project_status(job_store, p["id"], outputs_root)} for p in list_projects(outputs_root)]}

    @app.post("/api/projects")
    def api_create_project(payload: CreateProjectRequest, request: Request):
        user = _authenticated_user(request, auth_store)
        try:
            return {
                "project": create_project(
                    name=payload.name,
                    drama_id=payload.drama_id,
                    drama_name=payload.drama_name,
                    asset_code=payload.asset_code,
                    created_by=user["username"] if user else None,
                    outputs_root=outputs_root,
                    input_root=input_root,
                )
            }
        except ProjectExistsError:
            raise HTTPException(status_code=409, detail="Project already exists")

    @app.post("/api/projects/batch-import/preview")
    def api_batch_import_preview(payload: BatchImportRequest):
        try:
            return preview_batch_import(
                payload.drama_ids,
                outputs_root=outputs_root,
                episode_count_overrides=payload.episode_count_overrides,
            )
        except (ValueError, BatchImportError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/projects/batch-import/refresh-resource-index")
    def api_refresh_batch_import_resource_index():
        try:
            return refresh_baidu_material_index()
        except BatchImportError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/projects/batch-import")
    def api_batch_import(payload: BatchImportRequest, request: Request):
        user = _authenticated_user(request, auth_store)
        try:
            preview = preview_batch_import(payload.drama_ids, outputs_root=outputs_root,
                episode_count_overrides=payload.episode_count_overrides)
            ready = [item for item in preview.get("items", []) if item.get("status") == "ready"]
            items = [{**item, "stage": "batch_import", "project_id": f"batch-{item['drama_id']}-{uuid.uuid4().hex[:12]}"} for item in ready]
            job = job_store.submit("batch_import", items, created_by=user["username"] if user else None)
        except (ValueError, BatchImportError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"accepted": True, "job": job_api.batch_projection(job)}

    @app.get("/api/projects/batch-import/{job_id}")
    def api_batch_import_status(job_id: str):
        try:
            try:
                return {"job": job_api.batch_projection(job_store.get(job_id))}
            except FileNotFoundError:
                return {"job": get_batch_job(job_id, outputs_root=outputs_root)}
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Batch import job not found")

    @app.get("/api/jobs")
    def api_jobs():
        return {"jobs": job_store.list(), "counts": job_store.counts()}

    @app.get("/api/jobs/{job_id}")
    def api_job(job_id: str):
        try:
            return {"job": job_store.get(job_id)}
        except FileNotFoundError:
            raise HTTPException(404, "Job not found")

    @app.post("/api/jobs/{job_id}/cancel")
    def api_job_cancel(job_id: str):
        try:
            return {"job": job_store.cancel(job_id)}
        except FileNotFoundError:
            raise HTTPException(404, "Job not found")

    @app.post("/api/jobs/{job_id}/retry")
    def api_job_retry(job_id: str, item_id: str | None = None):
        try:
            return {"job": job_store.retry(job_id, item_id)}
        except FileNotFoundError:
            raise HTTPException(404, "Job not found")
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.delete("/api/projects/{project_id}")
    def api_delete_project(project_id: str):
        if any(i["status"] in ACTIVE for j in job_store.list(project_id, limit=-1) for i in j["items"] if i["project_id"] == project_id):
            raise HTTPException(409, "Project task already running or queued")
        try:
            deleted = delete_project(project_id, outputs_root=outputs_root, input_root=input_root)
            with job_store.transaction() as conn:
                conn.execute("DELETE FROM batch_reservations WHERE project_id=?", (project_id,))
            return {"project": deleted}
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ProjectTaskLockedError as exc:
            detail = "Project task already running"
            if exc.lock:
                detail = f"{detail}: {exc.lock.get('stage', 'unknown')}"
            raise HTTPException(status_code=409, detail=detail)

    @app.get("/api/projects/{project_id}/status")
    def api_project_status(project_id: str):
        try:
            return job_api.project_status(job_store, project_id, outputs_root)
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")

    @app.get("/api/projects/{project_id}/tasks")
    def api_project_tasks(project_id: str):
        try:
            return job_api.project_tasks(job_store, project_id, outputs_root)
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")

    @app.post("/api/projects/{project_id}/upload")
    def api_project_upload(project_id: str, files: list[UploadFile] = File(...)):
        saved = []
        try:
            for upload in files:
                saved.append(
                    save_uploaded_file(
                        project_id=project_id,
                        filename=upload.filename or "upload.bin",
                        fileobj=upload.file,
                        input_root=input_root,
                    )
                )
            return {"files": saved, "pairing": get_project_pairing(project_id, input_root, outputs_root)}
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/projects/{project_id}/pairing")
    def api_project_pairing(project_id: str):
        try:
            return get_project_pairing(project_id, input_root, outputs_root)
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")

    @app.get("/api/rules")
    def api_rules(request: Request):
        _require_rule_admin(request, auth_store)
        return {"rules": get_rule_library()}

    @app.get("/api/workbench/rule-library-options")
    def api_workbench_rule_library_options():
        return get_workbench_rule_library_options()

    @app.get("/api/workbench/rule-libraries")
    def api_workbench_rule_libraries(request: Request):
        _require_rule_admin(request, auth_store)
        return get_workbench_rule_libraries()

    @app.post("/api/workbench/rule-libraries")
    def api_add_workbench_rule_library(payload: WorkbenchRuleLibraryCreateRequest, request: Request):
        _require_rule_admin(request, auth_store)
        return add_workbench_rule_library(name=payload.name)

    @app.put("/api/workbench/rule-libraries/{library_id}")
    def api_update_workbench_rule_library(library_id: str, payload: WorkbenchRuleLibraryRequest, request: Request):
        _require_rule_admin(request, auth_store)
        try:
            return {"library": update_workbench_rule_library(library_id=library_id, payload=payload.model_dump())}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.delete("/api/workbench/rule-libraries/{library_id}")
    def api_delete_workbench_rule_library(library_id: str, request: Request):
        _require_rule_admin(request, auth_store)
        try:
            return delete_workbench_rule_library(library_id=library_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/workbench/rule-libraries/{library_id}/apply")
    def api_apply_workbench_rule_library(library_id: str, request: Request):
        _require_rule_admin(request, auth_store)
        try:
            return apply_workbench_rule_library(library_id=library_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/settings")
    def api_settings():
        return get_app_settings()

    @app.put("/api/settings/llm")
    def api_update_llm_settings(payload: LLMSettingsRequest):
        try:
            return {
                "llm": update_llm_settings(
                    api_key=payload.api_key,
                    base_url=payload.base_url,
                    model=payload.model,
                    clear_api_key=payload.clear_api_key,
                )
            }
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.put("/api/settings/render-preset")
    def api_update_render_preset(payload: RenderPresetRequest):
        try:
            return {"render": update_render_preset(selected=payload.selected, config_path=drama_config_path("settings.yaml"))}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.put("/api/rules/{kind}")
    def api_update_rules(kind: str, payload: RuleUpdateRequest, request: Request):
        _require_rule_admin(request, auth_store)
        try:
            return {"kind": kind, "rules": update_rule_file(kind=kind, payload=payload.model_dump(), rules_root=drama_config_path("rules"))}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/projects/{project_id}/process")
    def api_project_process(project_id: str, payload: ProcessProjectRequest, request: Request):
        if payload.stage not in VALID_PROCESS_STAGES:
            raise HTTPException(status_code=400, detail=f"Stage must be one of: {', '.join(VALID_PROCESS_STAGES)}")
        if not (outputs_root / project_id).exists() or not (input_root / project_id).exists():
            raise HTTPException(404, "Project not found")
        if payload.stage in {"full", "refresh_clips"} and payload.rule_library_id:
            try:
                _validate_process_rule_library(payload.rule_library_id)
            except ValueError as exc:
                raise HTTPException(400, str(exc))
        options = {"force": payload.force}
        if payload.stage in {"full", "refresh_clips"}:
            options.update(payload.model_dump(exclude={"stage", "retry", "force"}))
        user = _authenticated_user(request, auth_store)
        return job_api.submit_project(job_store, project_id, payload.stage, options,
            outputs_root=outputs_root, created_by=user["username"] if user else None, retry=payload.retry)

    @app.post("/api/projects/{project_id}/tasks/current/pause")
    def api_project_pause_current_task(project_id: str):
        current = job_api.project_tasks(job_store, project_id, outputs_root)["current"]
        if current and current.get("job_id"):
            job_store.cancel_item(current["job_id"], current["task_id"])
            return {"task": {**current, "pause_requested": True}}
        try:
            return {"task": request_project_task_pause(project_id, outputs_root=outputs_root)}
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    @app.get("/api/projects/{project_id}/clips")
    def api_project_clips(project_id: str):
        try:
            review_manifest = get_review_manifest(project_id, outputs_root)
            return {
                "clips": list_project_clips(project_id, outputs_root),
                "review_manifest": review_manifest,
            }
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")

    @app.get("/api/projects/{project_id}/review")
    def api_project_review(project_id: str):
        try:
            return get_project_review(project_id, outputs_root)
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")

    @app.get("/api/projects/{project_id}/exports/review-list.csv")
    def api_project_review_list_export(
        project_id: str,
        status: str = "all",
        risk: str = "all",
        hook: str = "all",
        breakpoint: str = "all",
    ):
        try:
            export = build_review_list_csv(
                project_id,
                outputs_root,
                status=status,
                risk=risk,
                hook=hook,
                breakpoint=breakpoint,
            )
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return Response(
            content=export["content"],
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{export["filename"]}"'},
        )

    @app.get("/api/projects/{project_id}/exports/diagnostics.zip")
    def api_project_diagnostics_export(project_id: str):
        try:
            export = build_project_diagnostics_zip(project_id, outputs_root)
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        return Response(
            content=export["content"],
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{export["filename"]}"'},
        )

    @app.post("/api/projects/{project_id}/clips/{clip_id}/review")
    def api_project_clip_review(project_id: str, clip_id: str, payload: ReviewClipRequest):
        try:
            decision = set_clip_review(
                project_id=project_id,
                clip_id=clip_id,
                status=payload.status,
                note=payload.note,
                outputs_root=outputs_root,
            )
            return {"decision": decision, "review": get_project_review(project_id, outputs_root)}
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ClipNotFoundError:
            raise HTTPException(status_code=404, detail="Clip not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/projects/{project_id}/review/batch")
    def api_project_review_batch(project_id: str, payload: BatchReviewRequest):
        try:
            result = batch_set_clip_review(
                project_id=project_id,
                clip_ids=payload.clip_ids,
                status=payload.status,
                note=payload.note,
                outputs_root=outputs_root,
            )
            return {**result, "review": get_project_review(project_id, outputs_root)}
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ClipNotFoundError:
            raise HTTPException(status_code=404, detail="Clip not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/projects/{project_id}/clips/{clip_id}/adjust")
    def api_project_clip_adjust(project_id: str, clip_id: str, payload: AdjustClipRequest):
        try:
            adjustment = adjust_clip_timing(
                project_id=project_id,
                clip_id=clip_id,
                start_delta_ms=payload.start_delta_ms,
                end_delta_ms=payload.end_delta_ms,
                note=payload.note,
                outputs_root=outputs_root,
                config_path=drama_config_path("settings.yaml"),
            )
            return {"adjustment": adjustment, "review": get_project_review(project_id, outputs_root)}
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ClipNotFoundError:
            raise HTTPException(status_code=404, detail="Clip not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/projects/{project_id}/exports/approved")
    def api_project_export_approved(project_id: str):
        try:
            return {"export": export_approved_clips(project_id, outputs_root)}
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ClipNotFoundError:
            raise HTTPException(status_code=404, detail="Clip not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/projects/{project_id}/exports/approved/download")
    def api_project_export_approved_download(project_id: str):
        try:
            path = resolve_approved_export_path(project_id, outputs_root)
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ExportNotFoundError:
            raise HTTPException(status_code=404, detail="Export not found")
        return FileResponse(path, media_type="application/zip", filename=path.name)

    @app.get("/api/projects/{project_id}/clips/{clip_id}/download")
    def api_project_clip_download(project_id: str, clip_id: str):
        try:
            path = resolve_clip_path(project_id, clip_id, outputs_root)
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ClipNotFoundError:
            raise HTTPException(status_code=404, detail="Clip not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return FileResponse(path, media_type="video/mp4", filename=path.name)

    @app.get("/api/projects/{project_id}/subtitles/{episode}/download")
    def api_project_episode_subtitle_download(project_id: str, episode: int):
        try:
            path = resolve_episode_subtitle_path(project_id, episode, outputs_root)
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Subtitle not found")
        return FileResponse(path, media_type="application/x-subrip", filename=path.name)

    @app.get("/api/projects/{project_id}/subtitle-studio")
    def api_subtitle_workspace(project_id: str):
        try:
            return get_subtitle_workspace(
                project_id,
                input_root=input_root,
                outputs_root=outputs_root,
                config_path=drama_config_path("settings.yaml"),
            )
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")

    @app.get("/api/projects/{project_id}/subtitle-studio/{episode}/review")
    def api_subtitle_review(project_id: str, episode: int):
        try:
            return get_subtitle_review(project_id, episode, outputs_root=outputs_root)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.put("/api/projects/{project_id}/subtitle-studio/{episode}/reference")
    def api_subtitle_reference(project_id: str, episode: int, payload: SubtitleReferenceRequest):
        try:
            return save_reference(project_id, episode, payload.text, outputs_root=outputs_root)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")

    @app.post("/api/projects/{project_id}/subtitle-studio/{episode}/reference-file")
    async def api_subtitle_reference_file(project_id: str, episode: int, file: UploadFile = File(...)):
        try:
            data = await file.read()
            if len(data) > 5 * 1024 * 1024:
                raise ValueError("Reference file is too large")
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("gb18030")
            return save_reference(project_id, episode, text, outputs_root=outputs_root)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except (UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.put("/api/projects/{project_id}/subtitle-studio/{episode}/cues")
    def api_subtitle_cues(project_id: str, episode: int, payload: SubtitleCueRequest):
        try:
            return save_manual_cues(
                project_id,
                episode,
                [item.model_dump() for item in payload.cues],
                outputs_root=outputs_root,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    def submit_studio(project_id, stage, options, request):
        user = _authenticated_user(request, auth_store)
        return job_api.submit_project(job_store, project_id, stage, options,
            outputs_root=outputs_root, created_by=user["username"] if user else None)

    @app.post("/api/projects/{project_id}/subtitle-studio/{episode}/asr")
    def api_subtitle_asr(project_id: str, episode: int, payload: SubtitleASRRequest, request: Request):
        return submit_studio(project_id, "subtitle_asr",
            {"episode": episode, "force": payload.force, "language": payload.language.strip() or "zh"}, request)

    @app.post("/api/projects/{project_id}/subtitle-studio/{episode}/correct")
    def api_subtitle_correct(project_id: str, episode: int, request: Request):
        return submit_studio(project_id, "subtitle_correct", {"episode": episode}, request)

    @app.post("/api/projects/{project_id}/subtitle-studio/{episode}/preview")
    def api_subtitle_preview(project_id: str, episode: int, payload: SubtitleRenderRequest, request: Request):
        return submit_studio(project_id, "subtitle_preview", {"episode": episode, "style": payload.model_dump()}, request)

    @app.post("/api/projects/{project_id}/subtitle-studio/{episode}/burn")
    def api_subtitle_burn(project_id: str, episode: int, payload: SubtitleRenderRequest, request: Request):
        return submit_studio(project_id, "subtitle_burn", {"episode": episode, "style": payload.model_dump()}, request)

    @app.get("/api/projects/{project_id}/subtitle-studio/{episode}/artifacts/{name}")
    def api_subtitle_artifact(project_id: str, episode: int, name: str):
        try:
            path = resolve_subtitle_artifact(project_id, episode, name, outputs_root=outputs_root)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Subtitle artifact not found")
        media = "application/octet-stream"
        if path.suffix == ".srt":
            media = "application/x-subrip"
        elif path.suffix == ".json":
            media = "application/json"
        elif path.suffix == ".txt":
            media = "text/plain"
        elif path.suffix == ".jpg":
            media = "image/jpeg"
        elif path.suffix == ".mp4":
            media = "video/mp4"
        return FileResponse(path, media_type=media, filename=path.name)

    @app.get("/api/projects/{project_id}/clips/{clip_id}/preview")
    def api_project_clip_preview(project_id: str, clip_id: str):
        try:
            path = resolve_clip_preview_path(
                project_id,
                clip_id,
                outputs_root=outputs_root,
                config_path=drama_config_path("settings.yaml"),
            )
        except ProjectNotFoundError:
            raise HTTPException(status_code=404, detail="Project not found")
        except ClipNotFoundError:
            raise HTTPException(status_code=404, detail="Clip not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return FileResponse(path, media_type="video/mp4", filename=path.name)

    @app.get("/api/health")
    def api_health():
        return {"ok": True}

    return app


def _requires_auth(path: str) -> bool:
    if not path.startswith("/api/"):
        return False
    if path == "/api/health" or path.startswith("/api/auth/"):
        return False
    return True


from web.backend.storage_paths import _default_auth_db_path, _resolve_storage_roots, _resolve_auth_db_path, drama_config_path


def _session_ttl_seconds() -> int:
    raw = os.getenv("WORKBENCH_SESSION_TTL_SECONDS")
    if not raw:
        return AUTH_SESSION_TTL_SECONDS
    try:
        return max(60, int(raw))
    except ValueError:
        return AUTH_SESSION_TTL_SECONDS


def _make_session_cookie(username: str) -> str:
    safe_username = username.replace("|", "")
    expires = int(time.time()) + _session_ttl_seconds()
    signature = _session_signature(safe_username, expires)
    return f"{safe_username}|{expires}|{signature}"


def _authenticated_user(request: Request, auth_store: AuthStore) -> dict | None:
    platform_user = getattr(request.state, "user", None)
    if platform_user:
        permissions = set(platform_user.get("permissions") or platform_user.get("capabilities") or [])
        return {
            "id": platform_user.get("id"),
            "username": platform_user.get("username"),
            "role": "admin" if permissions & {"drama.rule.manage", "drama.user.manage"} else "user",
            "permissions": sorted(permissions),
        }
    cookie = request.cookies.get(AUTH_COOKIE_NAME, "")
    parts = cookie.split("|")
    if len(parts) != 3:
        return None
    username, raw_expires, signature = parts
    try:
        expires = int(raw_expires)
    except ValueError:
        return None
    if expires < int(time.time()):
        return None
    expected = _session_signature(username, expires)
    if not hmac.compare_digest(signature, expected):
        return None
    return auth_store.get_user(username) if username else None


def _require_admin(request: Request, auth_store: AuthStore) -> dict:
    user = _authenticated_user(request, auth_store)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    if getattr(request.state, "user", None):
        if "drama.user.manage" not in set(user.get("permissions") or []):
            raise HTTPException(status_code=403, detail="Admin permission required")
    elif user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin permission required")
    return user


def _require_rule_admin(request: Request, auth_store: AuthStore) -> dict:
    if not getattr(request.state, "user", None):
        _require_local_rule_admin_host(request)
        return _require_admin(request, auth_store)
    user = _authenticated_user(request, auth_store)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    if "drama.rule.manage" not in set(user.get("permissions") or []):
        raise HTTPException(status_code=403, detail="Drama rule permission required")
    return user


def _require_local_rule_admin_host(request: Request) -> None:
    if not _rule_admin_local_only():
        return
    if not _is_local_request(request):
        raise HTTPException(status_code=403, detail="Rule admin is only available on this computer")


def _rule_admin_local_only() -> bool:
    raw = os.getenv("RULE_ADMIN_LOCAL_ONLY", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _is_local_request(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    host = host.split("%", 1)[0].strip().lower()
    return host in {"127.0.0.1", "::1", "localhost", "testclient"} or host.startswith("127.")


def _validate_process_rule_library(rule_library_id: str) -> None:
    options = get_workbench_rule_library_options().get("libraries", [])
    option = next((item for item in options if str(item.get("id", "")) == rule_library_id), None)
    if option is None:
        raise ValueError("Unknown rule library")
    if not bool(option.get("has_breakpoint_keywords")):
        raise ValueError("Selected rule library has no breakpoint keywords")


def _acquire_subtitle_lock(project_id: str, stage: str, outputs_root: Path) -> dict:
    try:
        return acquire_project_task_lock(project_id=project_id, stage=stage, outputs_root=outputs_root)
    except ProjectNotFoundError:
        raise HTTPException(status_code=404, detail="Project not found")
    except ProjectTaskLockedError as exc:
        active = exc.lock.get("stage", "unknown") if exc.lock else "unknown"
        raise HTTPException(status_code=409, detail=f"Project task already running: {active}")


def _session_signature(username: str, expires: int) -> str:
    message = f"{username}|{expires}".encode("utf-8")
    return hmac.new(AUTH_SECRET.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _run_locked_background_job(job, lock: dict, **kwargs) -> None:
    status = "completed"
    error = None
    try:
        with project_task_slot():
            job(**kwargs)
    except TaskPaused as exc:
        status = "paused"
        error = str(exc)
        _ensure_project_state_terminal(lock, status=status, error=error, outputs_root=kwargs.get("outputs_root", Path("outputs")))
    except Exception as exc:
        status = "failed"
        error = str(exc)
        _ensure_project_state_terminal(lock, status=status, error=error, outputs_root=kwargs.get("outputs_root", Path("outputs")))
        raise
    finally:
        try:
            finish_project_task_record(
                project_id=str(lock["project_id"]),
                task_id=str(lock["task_id"]),
                status=status,
                error=error,
                outputs_root=kwargs.get("outputs_root", Path("outputs")),
            )
        except Exception:
            pass
        release_project_task_lock(
            project_id=str(lock["project_id"]),
            task_id=str(lock["task_id"]),
            outputs_root=kwargs.get("outputs_root", Path("outputs")),
        )


def _ensure_project_state_terminal(lock: dict, *, status: str, error: str, outputs_root: Path) -> None:
    """Cover orchestration errors that happen between individual stage guards."""
    requested_stage = str(lock.get("stage", ""))
    if requested_stage.startswith("subtitle_"):
        return
    project_id = str(lock.get("project_id", ""))
    state_path = outputs_root / project_id / "state.json"
    fallback_stage = {
        "preprocess": "preprocess",
        "subtitle": "subtitle",
        "full": "preprocess",
        "refresh_clips": "detect",
    }.get(requested_stage)
    if fallback_stage is None:
        return
    try:
        state = load_state(state_path, drama_id=project_id)
        stage = state.current_stage or fallback_stage
        if status == "paused":
            if state.status != "paused":
                mark_stage_paused(state_path, drama_id=project_id, stage=stage, message=error)
        elif state.status != "failed":
            mark_stage_failed(state_path, drama_id=project_id, stage=stage, error=error)
    except Exception:
        # Preserve the original task error; task history still records failure.
        return
