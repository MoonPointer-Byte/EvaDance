import json
import shutil
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from slicer.environment import CheckResult
from slicer.models import SubtitleLine
from slicer.subtitle_gen.srt_utils import write_srt
from web.backend.app import _run_locked_background_job, create_app
from web.backend.services import acquire_project_task_lock, create_project, initialize_workbench_rule_libraries


def _run_queued(app):
    # API tests explicitly drive the real queue; request completion no longer executes work.
    import importlib
    from web.backend.worker import Worker
    api = importlib.import_module("web.backend.app")
    jobs = app.state.job_store.list()
    def handler(item, store, outputs, inputs):
        names = {"full": "run_full_pipeline_job", "subtitle": "run_subtitle_job",
                 "preprocess": "run_preprocess_job", "refresh_clips": "run_refresh_clips_job",
                 "subtitle_preview": "run_subtitle_preview_job"}
        getattr(api, names[item["payload"]["stage"]])(
            **item["payload"]["options"], project_id=item["project_id"],
            outputs_root=outputs, input_root=inputs, task_id=item["id"])
    root = app.state.auth_store.db_path.parent.parent
    worker = Worker(app.state.job_store, outputs_root=root / "outputs",
                    input_root=root / "data" / "input", handler=handler)
    worker.acquire()
    try:
        while item := worker.tick():
            worker.execute(item)
    finally:
        worker.close()


def _authenticated_client(app):
    client = TestClient(app)
    response = client.post("/api/auth/login", json={"username": "LW", "password": "123456"})
    assert response.status_code == 200
    return client


def test_web_app_requires_login(tmp_path: Path) -> None:
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = TestClient(app)

    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/auth/me").json()["authenticated"] is False

    bad = client.post("/api/auth/login", json={"username": "LW", "password": "bad"})
    assert bad.status_code == 401

    logged_in = client.post("/api/auth/login", json={"username": "LW", "password": "123456"})
    assert logged_in.status_code == 200
    assert logged_in.json()["role"] == "admin"
    assert client.get("/api/auth/me").json()["user"]["role"] == "admin"
    assert client.get("/api/projects").status_code == 200

    logged_out = client.post("/api/auth/logout")
    assert logged_out.status_code == 200
    assert client.get("/api/projects").status_code == 401


def test_web_app_admin_user_management(tmp_path: Path) -> None:
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    admin = _authenticated_client(app)

    loaded = admin.get("/api/users")
    assert loaded.status_code == 200
    assert loaded.json()["users"][0]["username"] == "LW"
    assert loaded.json()["users"][0]["role"] == "admin"

    created = admin.post("/api/users", json={"username": "editor", "password": "secret1", "role": "user"})
    assert created.status_code == 200
    assert created.json()["user"]["role"] == "user"
    stored_hash = app.state.auth_store.password_hash_for_test("editor")
    assert stored_hash and "secret1" not in stored_hash
    assert stored_hash.startswith("pbkdf2_sha256$")

    user_client = TestClient(app)
    user_login = user_client.post("/api/auth/login", json={"username": "editor", "password": "secret1"})
    assert user_login.status_code == 200
    assert user_login.json()["role"] == "user"
    assert user_client.get("/api/users").status_code == 403
    options = user_client.get("/api/workbench/rule-library-options")
    assert options.status_code == 200
    assert "hook" not in options.json()["libraries"][0]
    assert "breakpoint" not in options.json()["libraries"][0]
    assert user_client.get("/api/workbench/rule-libraries").status_code == 403
    assert user_client.get("/api/rules").status_code == 403

    changed = admin.put("/api/users/editor/password", json={"password": "secret2"})
    assert changed.status_code == 200
    old_login = TestClient(app).post("/api/auth/login", json={"username": "editor", "password": "secret1"})
    assert old_login.status_code == 401
    new_login = TestClient(app).post("/api/auth/login", json={"username": "editor", "password": "secret2"})
    assert new_login.status_code == 200

    current_delete = admin.delete("/api/users/LW")
    assert current_delete.status_code == 400
    assert "Cannot delete current user" in current_delete.json()["detail"]

    deleted = admin.delete("/api/users/editor")
    assert deleted.status_code == 200
    assert deleted.json()["user"]["deleted"] is True
    deleted_login = TestClient(app).post("/api/auth/login", json={"username": "editor", "password": "secret2"})
    assert deleted_login.status_code == 401


def test_rule_admin_is_blocked_for_non_local_clients(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RULE_ADMIN_LOCAL_ONLY", "1")
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    remote_admin = TestClient(app, client=("203.0.113.10", 50000))

    login = remote_admin.post("/api/auth/login", json={"username": "LW", "password": "123456"})
    assert login.status_code == 200
    assert remote_admin.get("/rules-admin").status_code == 403
    assert remote_admin.get("/api/workbench/rule-libraries").status_code == 403
    assert remote_admin.get("/api/rules").status_code == 403

    options = remote_admin.get("/api/workbench/rule-library-options")
    assert options.status_code == 200
    assert "hook" not in options.json()["libraries"][0]
    assert "breakpoint" not in options.json()["libraries"][0]


def test_web_app_create_upload_pairing(tmp_path: Path) -> None:
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)

    created = client.post("/api/projects", json={"name": "Demo Upload"})
    assert created.status_code == 200
    project_id = created.json()["project"]["id"]

    uploaded = client.post(
        f"/api/projects/{project_id}/upload",
        files=[
            ("files", ("ep01.mp4", b"fake video", "video/mp4")),
            ("files", ("ep01.srt", b"1\n", "application/x-subrip")),
        ],
    )
    assert uploaded.status_code == 200
    pairing = uploaded.json()["pairing"]
    assert pairing["episodes"][0]["episode"] == 1
    assert pairing["episodes"][0]["video_present"]
    assert pairing["episodes"][0]["srt_present"]

    status = client.get(f"/api/projects/{project_id}/status")
    assert status.status_code == 200
    assert status.json()["message"] == "Project created"


def test_web_app_upload_zip_extracts_supported_episode_files(tmp_path: Path) -> None:
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)
    created = client.post("/api/projects", json={"name": "Zip Upload"})
    project_id = created.json()["project"]["id"]

    archive_bytes = BytesIO()
    with zipfile.ZipFile(archive_bytes, "w") as archive:
        archive.writestr("videos/ep01.mp4", b"video")
        archive.writestr("subs/ep01.srt", b"1\n")
        archive.writestr("notes/readme.txt", b"ignore me")
        archive.writestr("../escape/ep02.mp4", b"also flattened")
    archive_bytes.seek(0)

    uploaded = client.post(
        f"/api/projects/{project_id}/upload",
        files=[("files", ("materials.zip", archive_bytes.getvalue(), "application/zip"))],
    )

    assert uploaded.status_code == 200
    saved = uploaded.json()["files"][0]
    assert saved["extracted_count"] == 3
    assert saved["skipped_count"] == 1
    input_dir = tmp_path / "data" / "input" / project_id
    assert (input_dir / "ep01.mp4").exists()
    assert (input_dir / "ep01.srt").exists()
    assert (input_dir / "ep02.mp4").exists()
    pairing = uploaded.json()["pairing"]
    assert pairing["summary"]["video_count"] == 2
    assert pairing["summary"]["srt_count"] == 1
    assert pairing["summary"]["video_zip_files"] == ["materials.zip"]
    assert pairing["summary"]["srt_zip_files"] == ["materials.zip"]
    assert pairing["episodes"][0]["video_present"] is True
    assert pairing["episodes"][0]["uploaded_srt_present"] is True


def test_web_app_create_project_with_drama_metadata(tmp_path: Path) -> None:
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)

    created = client.post(
        "/api/projects",
        json={
            "drama_id": "AIGC202607120001",
            "drama_name": "英语暗神誓",
            "asset_code": "21441",
        },
    )

    assert created.status_code == 200
    project = created.json()["project"]
    assert project["name"] == "AIGC202607120001-英语暗神誓-21441"
    assert project["drama_id"] == "AIGC202607120001"
    listed = client.get("/api/projects").json()["projects"]
    assert listed[0]["name"] == "AIGC202607120001-英语暗神誓-21441"
    assert listed[0]["asset_code"] == "21441"


def test_web_app_batch_import_preview_start_and_status(tmp_path: Path, monkeypatch) -> None:
    outputs = tmp_path / "outputs"
    app = create_app(outputs_root=outputs, input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)
    preview = {
        "items": [
            {
                "drama_id": "22609",
                "drama_name": "Demo Drama",
                "asset_code": "ASSET001",
                "project_name": "22609-Demo Drama-ASSET001",
                "resource_dir": "/Volumes/share/drama",
                "source_dir": "/Volumes/share/drama/正片",
                "video_count": 2,
                "episode_count": 2,
                "status": "ready",
            }
        ],
        "summary": {"total": 1, "ready": 1, "duplicate": 0, "error": 0},
    }
    monkeypatch.setattr("web.backend.app.preview_batch_import", lambda *args, **kwargs: preview)
    monkeypatch.setattr("web.backend.app.start_batch_job", lambda *args, **kwargs: None)

    checked = client.post("/api/projects/batch-import/preview", json={"drama_ids": "22609"})
    assert checked.status_code == 200
    assert checked.json()["summary"]["ready"] == 1

    started = client.post("/api/projects/batch-import", json={"drama_ids": ["22609"]})
    assert started.status_code == 200
    job_id = started.json()["job"]["id"]
    status = client.get(f"/api/projects/batch-import/{job_id}")
    assert status.status_code == 200
    assert status.json()["job"]["items"][0]["drama_id"] == "22609"


def test_web_app_delete_project(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)
    created = client.post("/api/projects", json={"name": "Delete Me"})
    project_id = created.json()["project"]["id"]

    deleted = client.delete(f"/api/projects/{project_id}")

    assert deleted.status_code == 200
    assert deleted.json()["project"]["deleted"] is True
    assert not (outputs / project_id).exists()
    assert not (input_root / project_id).exists()
    assert client.get(f"/api/projects/{project_id}/status").status_code == 404


def test_web_app_pairing_includes_generated_episode_srt(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)
    created = client.post("/api/projects", json={"name": "Generated SRT"})
    project_id = created.json()["project"]["id"]
    (input_root / project_id / "ep01.mp4").write_bytes(b"video")
    srt_path = outputs / project_id / "episode_subtitles" / "ep01" / "ep01.srt"
    srt_path.parent.mkdir(parents=True)
    srt_path.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")

    pairing = client.get(f"/api/projects/{project_id}/pairing")

    assert pairing.status_code == 200
    episode = pairing.json()["episodes"][0]
    assert episode["srt_present"] is True
    assert episode["srt_source"] == "generated"
    assert episode["generated_srt"] == "ep01.srt"
    assert pairing.json()["summary"]["generated_srt_count"] == 1
    downloaded = client.get(episode["generated_srt_download_url"])
    assert downloaded.status_code == 200
    assert downloaded.text.startswith("1\n")


def test_web_app_settings_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    shutil.copy2(Path(__file__).resolve().parents[1] / "config" / "settings.yaml", config_dir / "settings.yaml")
    monkeypatch.setenv("DRAMA_CONFIG_ROOT", str(config_dir))
    monkeypatch.setenv("DRAMA_RULES_ROOT", str(config_dir / "rules"))
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setattr(
        "web.backend.services.check_ffmpeg",
        lambda ffmpeg_path="ffmpeg", ffprobe_path="ffprobe": [
            CheckResult("ffmpeg", True, "/usr/bin/ffmpeg"),
            CheckResult("ffmpeg_libass", False, "libass filters missing"),
        ],
    )
    monkeypatch.setattr(
        "web.backend.services.check_python_packages",
        lambda: [CheckResult("pydantic", True, "installed")],
    )
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)

    loaded = client.get("/api/settings")
    assert loaded.status_code == 200
    assert loaded.json()["llm"]["configured"] is False
    assert loaded.json()["render"]["selected"] == "tiktok_720p"
    assert "vertical_1080p" in loaded.json()["render"]["profiles"]
    assert loaded.json()["environment"]["summary"] == {"ok": 2, "total": 3, "status": "needs_attention"}

    saved = client.put(
        "/api/settings/llm",
        json={
            "api_key": "sk-test-secret",
            "base_url": "https://llm.example/v1/",
            "model": "demo-model",
        },
    )
    saved_payload = saved.json()

    assert saved.status_code == 200
    assert saved_payload["llm"]["configured"] is True
    assert saved_payload["llm"]["source"] == "local"
    assert saved_payload["llm"]["base_url"] == "https://llm.example/v1"
    assert "sk-test-secret" not in json.dumps(saved_payload)
    assert json.loads((tmp_path / "config" / "local_settings.json").read_text(encoding="utf-8"))["llm"]["api_key"] == "sk-test-secret"

    invalid = client.put("/api/settings/llm", json={"base_url": "localhost:8080", "model": "demo-model"})
    assert invalid.status_code == 400

    render_saved = client.put("/api/settings/render-preset", json={"selected": "vertical_1080p"})
    assert render_saved.status_code == 200
    assert render_saved.json()["render"]["selected"] == "vertical_1080p"
    assert render_saved.json()["render"]["effective"]["target_width"] == 1080
    invalid_render = client.put("/api/settings/render-preset", json={"selected": "missing"})
    assert invalid_render.status_code == 400


def test_web_app_start_full_pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)
    calls: list[dict[str, object]] = []

    def fake_run_full_pipeline_job(**kwargs) -> None:
        calls.append(kwargs)

    monkeypatch.setattr("web.backend.app.run_full_pipeline_job", fake_run_full_pipeline_job)
    created = client.post("/api/projects", json={"name": "Full Run"})
    project_id = created.json()["project"]["id"]

    response = client.post(
        f"/api/projects/{project_id}/process",
        json={
            "stage": "full",
            "render_limit": 3,
            "min_clip_duration_sec": 20,
            "target_clip_count": 25,
            "hook_usage_limits": {"5": 2, "4": 1, "3": 1, "2": 1, "1": 1},
            "breakpoint_usage_limit": 2,
            "only_auto_pass": True,
        },
    )

    assert response.status_code == 200
    assert response.json()["accepted"] is True
    assert response.json()["stage"] == "full"
    assert response.json()["task_id"]
    assert not calls
    assert response.json()["status"] == "queued"
    _run_queued(app)
    assert calls[0]["project_id"] == project_id
    assert calls[0]["render_limit"] == 3
    assert calls[0]["min_clip_duration_sec"] == 20
    assert calls[0]["target_clip_count"] == 25
    assert calls[0]["hook_usage_limits"] == {"5": 2, "4": 1, "3": 1, "2": 1, "1": 1}
    assert calls[0]["breakpoint_usage_limit"] == 2
    assert calls[0]["only_auto_pass"] is True
    tasks = client.get(f"/api/projects/{project_id}/tasks")
    assert tasks.status_code == 200
    assert tasks.json()["current"] is None
    assert tasks.json()["history"][0]["stage"] == "full"
    assert tasks.json()["history"][0]["status"] == "completed"


def test_web_app_start_subtitle_generation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)
    calls: list[dict[str, object]] = []

    def fake_run_subtitle_job(**kwargs) -> None:
        calls.append(kwargs)

    monkeypatch.setattr("web.backend.app.run_subtitle_job", fake_run_subtitle_job)
    created = client.post("/api/projects", json={"name": "Subtitle Run"})
    project_id = created.json()["project"]["id"]

    response = client.post(
        f"/api/projects/{project_id}/process",
        json={"stage": "subtitle", "force": True},
    )

    assert response.status_code == 200
    assert response.json()["accepted"] is True
    assert response.json()["stage"] == "subtitle"
    assert not calls
    assert response.json()["status"] == "queued"
    _run_queued(app)
    assert calls[0]["project_id"] == project_id
    assert calls[0]["force"] is True
    tasks = client.get(f"/api/projects/{project_id}/tasks")
    assert tasks.status_code == 200
    assert tasks.json()["history"][0]["stage"] == "subtitle"
    assert tasks.json()["history"][0]["status"] == "completed"


def test_web_app_subtitle_studio_workflow_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)
    project_id = client.post("/api/projects", json={"name": "Subtitle Studio"}).json()["project"]["id"]
    (input_root / project_id / "ep01.mp4").write_bytes(b"video")
    episode_dir = outputs / project_id / "subtitle_studio" / "ep01"
    write_srt(
        [SubtitleLine(index=1, start_ms=500, end_ms=1600, text="原始台词")],
        episode_dir / "asr_raw.srt",
    )

    workspace = client.get(f"/api/projects/{project_id}/subtitle-studio")
    assert workspace.status_code == 200
    assert workspace.json()["episodes"][0]["episode"] == 1

    reference = client.put(
        f"/api/projects/{project_id}/subtitle-studio/1/reference",
        json={"text": "参考台词"},
    )
    assert reference.status_code == 200

    edited = client.put(
        f"/api/projects/{project_id}/subtitle-studio/1/cues",
        json={"cues": [{"index": 1, "text": "校对台词"}]},
    )
    assert edited.status_code == 200
    assert edited.json()["cues"][0]["start_ms"] == 500
    assert edited.json()["cues"][0]["changed"] is True

    downloaded = client.get(f"/api/projects/{project_id}/subtitle-studio/1/artifacts/subtitle_corrected.srt")
    assert downloaded.status_code == 200
    assert "校对台词" in downloaded.text

    calls = []
    monkeypatch.setattr("web.backend.app.run_subtitle_preview_job", lambda **kwargs: calls.append(kwargs))
    started = client.post(
        f"/api/projects/{project_id}/subtitle-studio/1/preview",
        json={"font": "Hiragino Sans GB", "font_size": 52, "style": "outline", "margin_v": 140},
    )
    assert started.status_code == 200
    assert started.json()["stage"] == "subtitle_preview"
    assert not calls
    _run_queued(app)
    assert calls[0]["style"]["font_size"] == 52


def test_web_app_start_refresh_clips(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)
    calls: list[dict[str, object]] = []

    def fake_run_refresh_clips_job(**kwargs) -> None:
        calls.append(kwargs)

    monkeypatch.setattr("web.backend.app.run_refresh_clips_job", fake_run_refresh_clips_job)
    created = client.post("/api/projects", json={"name": "Refresh Clips"})
    project_id = created.json()["project"]["id"]

    response = client.post(
        f"/api/projects/{project_id}/process",
        json={"stage": "refresh_clips", "force": True, "render_limit": 2, "breakpoint_usage_limit": 3},
    )

    assert response.status_code == 200
    assert response.json()["accepted"] is True
    assert response.json()["stage"] == "refresh_clips"
    assert not calls
    assert response.json()["status"] == "queued"
    _run_queued(app)
    assert calls[0]["project_id"] == project_id
    assert calls[0]["force"] is True
    assert calls[0]["render_limit"] == 2
    assert calls[0]["breakpoint_usage_limit"] == 3


def test_web_app_rejects_process_when_project_locked(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)
    created = client.post("/api/projects", json={"name": "Locked Run"})
    project_id = created.json()["project"]["id"]
    (outputs / project_id / "task.lock").write_text(
        json.dumps({"project_id": project_id, "stage": "full", "task_id": "existing"}),
        encoding="utf-8",
    )

    response = client.post(f"/api/projects/{project_id}/process", json={"stage": "full"})

    assert response.status_code == 409
    assert "Project task already running" in response.json()["detail"]


def test_web_app_retry_failed_project_clears_stale_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)
    calls: list[dict[str, object]] = []

    def fake_run_preprocess_job(**kwargs) -> None:
        calls.append(kwargs)

    monkeypatch.setattr("web.backend.app.run_preprocess_job", fake_run_preprocess_job)
    created = client.post("/api/projects", json={"name": "Retry Run"})
    project_id = created.json()["project"]["id"]
    state_path = outputs / project_id / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["status"] = "failed"
    state["message"] = "previous failure"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    (outputs / project_id / "task.lock").write_text(
        json.dumps({"project_id": project_id, "stage": "preprocess", "task_id": "stale"}),
        encoding="utf-8",
    )

    response = client.post(
        f"/api/projects/{project_id}/process",
        json={"stage": "preprocess", "retry": True, "force": True},
    )

    assert response.status_code == 200
    assert response.json()["accepted"] is True
    assert not calls
    assert response.json()["status"] == "queued"
    _run_queued(app)
    assert calls[0]["project_id"] == project_id
    assert calls[0]["force"] is True
    assert not (outputs / project_id / "task.lock").exists()


def test_web_app_pause_current_task(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)
    created = client.post("/api/projects", json={"name": "Pause Current"})
    project_id = created.json()["project"]["id"]
    lock = {"project_id": project_id, "stage": "subtitle", "task_id": "running-task", "pid": 1}
    (outputs / project_id / "task.lock").write_text(json.dumps(lock), encoding="utf-8")

    paused = client.post(f"/api/projects/{project_id}/tasks/current/pause")
    tasks = client.get(f"/api/projects/{project_id}/tasks")

    assert paused.status_code == 200
    assert paused.json()["task"]["pause_requested"] is True
    assert tasks.json()["current"]["pause_requested"] is True


def test_web_app_rejects_unknown_process_stage(tmp_path: Path) -> None:
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)
    created = client.post("/api/projects", json={"name": "Bad Stage"})
    project_id = created.json()["project"]["id"]

    response = client.post(f"/api/projects/{project_id}/process", json={"stage": "bad_stage"})

    assert response.status_code == 400
    assert "preprocess, subtitle, full, refresh_clips" in response.json()["detail"]


def test_web_app_rules_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DRAMA_CONFIG_ROOT", str(tmp_path / "config"))
    monkeypatch.setenv("DRAMA_RULES_ROOT", str(tmp_path / "config" / "rules"))
    rules_dir = tmp_path / "config" / "rules"
    rules_dir.mkdir(parents=True)
    (rules_dir / "hook_rules.yaml").write_text(
        """
patterns:
  emotion:
    star: 5
    keywords:
      - dead
    false_positive: []
  supernatural:
    star: 5
    keywords: []
  identity:
    star: 4
    keywords: []
  visual:
    star: 4
    silence_gap_ms: 3000
    needs_visual_confirm: true
  suspense:
    star: 3
    keywords: []
    ellipsis_patterns:
      - "?"
strong_tension_keywords: []
weak_tension_keywords: []
""",
        encoding="utf-8",
    )
    (rules_dir / "breakpoint_rules.yaml").write_text(
        """
patterns:
  suspense_reveal:
    star: 4
    keywords: []
  sudden_action:
    star: 4
    keywords: []
  identity_expose:
    star: 4
    keywords: []
  relation_shift:
    star: 3
    keywords: []
false_positive: []
""",
        encoding="utf-8",
    )
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)

    loaded = client.get("/api/rules")
    assert loaded.status_code == 200
    assert loaded.json()["rules"]["hook"]["patterns"]["emotion"]["keywords"] == ["dead"]

    payload = loaded.json()["rules"]["hook"]
    payload["patterns"]["emotion"]["keywords"].append("betray")
    saved = client.put("/api/rules/hook", json=payload)

    assert saved.status_code == 200
    assert "betray" in saved.json()["rules"]["patterns"]["emotion"]["keywords"]
    assert "betray" in (rules_dir / "hook_rules.yaml").read_text(encoding="utf-8")

    invalid = client.put("/api/rules/hook", json={"patterns": {"bad": {}}})
    assert invalid.status_code == 400


def test_web_app_workbench_rule_library_add_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DRAMA_CONFIG_ROOT", str(tmp_path / "config"))
    monkeypatch.setenv("DRAMA_RULES_ROOT", str(tmp_path / "config" / "rules"))
    rules_dir = tmp_path / "config" / "rules"
    rules_dir.mkdir(parents=True)
    (rules_dir / "hook_rules.yaml").write_text("patterns: {}\nstrong_tension_keywords: []\nweak_tension_keywords: []\n", encoding="utf-8")
    (rules_dir / "breakpoint_rules.yaml").write_text("patterns: {}\nfalse_positive: []\n", encoding="utf-8")
    initialize_workbench_rule_libraries(
        library_path=tmp_path / "config" / "rule_libraries.json",
        rules_root=rules_dir,
    )
    app = create_app(outputs_root=tmp_path / "outputs", input_root=tmp_path / "data" / "input")
    client = _authenticated_client(app)

    loaded = client.get("/api/workbench/rule-libraries")
    assert loaded.status_code == 200
    assert len(loaded.json()["libraries"]) == 1
    options = client.get("/api/workbench/rule-library-options")
    assert options.status_code == 200
    assert list(options.json()["libraries"][0]) == ["id", "slot", "name", "has_breakpoint_keywords", "updated_at"]

    added = client.post("/api/workbench/rule-libraries", json={"name": "新增规则"})
    assert added.status_code == 200
    assert [item["slot"] for item in added.json()["libraries"]] == [1, 2]
    new_id = added.json()["libraries"][1]["id"]

    deleted = client.delete(f"/api/workbench/rule-libraries/{new_id}")
    assert deleted.status_code == 200
    assert len(deleted.json()["libraries"]) == 1

    last = client.delete(f"/api/workbench/rule-libraries/{deleted.json()['libraries'][0]['id']}")
    assert last.status_code == 400
    assert "At least one rule library" in last.json()["detail"]


def test_web_app_review_endpoints(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = outputs / "demo"
    clips_dir = project / "clips"
    clips_dir.mkdir(parents=True)
    input_root.mkdir(parents=True)
    clip_path = clips_dir / "clip_one.mp4"
    clip_path.write_bytes(b"fake video")
    (project / "render_manifest.json").write_text(
        json.dumps(
            [
                {
                    "recipe_id": "recipe_one",
                    "output_path": str(clip_path),
                    "duration_ms": 1200,
                    "width": 720,
                    "height": 1280,
                    "subtitle_count": 1,
                    "segment_count": 1,
                    "status": "rendered",
                    "warnings": [],
                }
            ]
        ),
        encoding="utf-8",
    )
    (project / "review_manifest.json").write_text(
        json.dumps(
            {
                "total_recipes": 1,
                "counts": {"by_status": {"needs_review": 1}},
                "recipes": [
                    {
                        "id": "recipe_one",
                        "priority_score": 12.0,
                        "coherence_score": 8,
                        "duration_tier": "S",
                        "review_status": "needs_review",
                        "review_reasons": ["cross_episode"],
                        "segments": [{"episode": 1, "start_ms": 0, "end_ms": 1200}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)

    review = client.get("/api/projects/demo/review")
    assert review.status_code == 200
    assert review.json()["counts"]["needs_review"] == 1

    exported_list = client.get("/api/projects/demo/exports/review-list.csv?status=needs_review&risk=cross_episode")
    assert exported_list.status_code == 200
    assert exported_list.headers["content-type"].startswith("text/csv")
    assert "attachment; filename=\"demo_review_list_needs_review_cross_episode.csv\"" in exported_list.headers["content-disposition"]
    assert "成片ID,方案ID,审核状态" in exported_list.text
    assert "recipe_one" in exported_list.text

    invalid_list = client.get("/api/projects/demo/exports/review-list.csv?hook=bad")
    assert invalid_list.status_code == 400

    approved = client.post("/api/projects/demo/clips/clip_one/review", json={"status": "approved"})
    assert approved.status_code == 200
    assert approved.json()["review"]["counts"]["approved"] == 1

    rejected = client.post(
        "/api/projects/demo/review/batch",
        json={"clip_ids": ["clip_one"], "status": "rejected"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["review"]["counts"]["rejected"] == 1


def test_web_app_adjust_clip_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = outputs / "demo"
    clips_dir = project / "clips"
    clips_dir.mkdir(parents=True)
    input_root.mkdir(parents=True)
    clip_path = clips_dir / "clip_one.mp4"
    clip_path.write_bytes(b"fake video")
    (project / "render_manifest.json").write_text(
        json.dumps(
            [
                {
                    "recipe_id": "recipe_one",
                    "output_path": str(clip_path),
                    "duration_ms": 1200,
                    "width": 720,
                    "height": 1280,
                    "subtitle_count": 1,
                    "segment_count": 1,
                    "status": "rendered",
                    "warnings": [],
                }
            ]
        ),
        encoding="utf-8",
    )
    (project / "review_manifest.json").write_text(
        json.dumps(
            {
                "total_recipes": 1,
                "recipes": [
                    {
                        "id": "recipe_one",
                        "priority_score": 12.0,
                        "coherence_score": 8,
                        "duration_tier": "S",
                        "review_status": "needs_review",
                        "review_reasons": [],
                        "segments": [{"episode": 1, "start_ms": 0, "end_ms": 1200}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    calls: list[dict[str, object]] = []

    def fake_adjust_clip_timing(**kwargs):
        calls.append(kwargs)
        return {
            "clip_id": "clip_one",
            "recipe_id": "recipe_one",
            "adjustment": {"start_offset_ms": -1000, "end_offset_ms": 0},
            "rendered": {"output_path": str(clip_path)},
        }

    monkeypatch.setattr("web.backend.app.adjust_clip_timing", fake_adjust_clip_timing)
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)

    response = client.post(
        "/api/projects/demo/clips/clip_one/adjust",
        json={"start_delta_ms": -1000, "end_delta_ms": 0, "note": "手动微调"},
    )

    assert response.status_code == 200
    assert calls[0]["clip_id"] == "clip_one"
    assert calls[0]["start_delta_ms"] == -1000
    assert response.json()["adjustment"]["adjustment"]["start_offset_ms"] == -1000
    assert response.json()["review"]["counts"]["needs_review"] == 1


def test_web_app_clip_preview_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = outputs / "demo"
    preview_dir = project / "previews"
    preview_dir.mkdir(parents=True)
    input_root.mkdir(parents=True)
    preview_path = preview_dir / "clip_one_360p.mp4"
    preview_path.write_bytes(b"preview video")

    def fake_resolve_clip_preview_path(*args, **kwargs):
        return preview_path

    monkeypatch.setattr("web.backend.app.resolve_clip_preview_path", fake_resolve_clip_preview_path)
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)

    response = client.get("/api/projects/demo/clips/clip_one/preview")

    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    assert response.content == b"preview video"


def test_web_app_export_approved_clips(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = outputs / "demo"
    clips_dir = project / "clips"
    clips_dir.mkdir(parents=True)
    input_root.mkdir(parents=True)
    clip_path = clips_dir / "clip_one.mp4"
    clip_path.write_bytes(b"fake video")
    (project / "render_manifest.json").write_text(
        json.dumps(
            [
                {
                    "recipe_id": "recipe_one",
                    "output_path": str(clip_path),
                    "duration_ms": 1200,
                    "width": 720,
                    "height": 1280,
                    "subtitle_count": 1,
                    "segment_count": 1,
                    "status": "rendered",
                    "warnings": [],
                }
            ]
        ),
        encoding="utf-8",
    )
    (project / "review_manifest.json").write_text(
        json.dumps(
            {
                "total_recipes": 1,
                "recipes": [
                    {
                        "id": "recipe_one",
                        "priority_score": 12.0,
                        "coherence_score": 8,
                        "duration_tier": "S",
                        "review_status": "needs_review",
                        "review_reasons": [],
                        "segments": [{"episode": 1, "start_ms": 0, "end_ms": 1200}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)

    empty_export = client.post("/api/projects/demo/exports/approved")
    assert empty_export.status_code == 400

    approved = client.post("/api/projects/demo/clips/clip_one/review", json={"status": "approved"})
    assert approved.status_code == 200
    exported = client.post("/api/projects/demo/exports/approved")
    assert exported.status_code == 200
    assert exported.json()["export"]["count"] == 1

    downloaded = client.get("/api/projects/demo/exports/approved/download")
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"] == "application/zip"


def test_web_app_download_project_diagnostics(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = outputs / "demo"
    project.mkdir(parents=True)
    input_root.mkdir(parents=True)
    (project / "state.json").write_text(
        json.dumps(
            {
                "drama_id": "demo",
                "status": "completed",
                "current_stage": "render",
                "progress": 100,
                "message": "done",
                "stages": {},
            }
        ),
        encoding="utf-8",
    )
    (project / "task_history.json").write_text(json.dumps({"project_id": "demo", "items": []}), encoding="utf-8")
    app = create_app(outputs_root=outputs, input_root=input_root)
    client = _authenticated_client(app)

    response = client.get("/api/projects/demo/exports/diagnostics.zip")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "attachment; filename=\"demo_diagnostics.zip\"" in response.headers["content-disposition"]
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        names = set(archive.namelist())
    assert "diagnostics_manifest.json" in names
    assert "project/state.json" in names
    assert "project/task_history.json" in names


def test_background_orchestration_failure_marks_overall_failed_and_releases_lock(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = create_project(name="Failure Demo", outputs_root=outputs, input_root=input_root)
    project_id = project["id"]
    lock = acquire_project_task_lock(project_id=project_id, stage="full", outputs_root=outputs)

    def fail_before_first_stage(**_kwargs) -> None:
        raise RuntimeError("orchestration failed")

    with pytest.raises(RuntimeError, match="orchestration failed"):
        _run_locked_background_job(
            fail_before_first_stage,
            lock,
            project_id=project_id,
            outputs_root=outputs,
        )

    state = json.loads((outputs / project_id / "state.json").read_text(encoding="utf-8"))
    history = json.loads((outputs / project_id / "task_history.json").read_text(encoding="utf-8"))
    assert state["status"] == "failed"
    assert state["stages"]["preprocess"]["status"] == "failed"
    assert history["items"][-1]["status"] == "failed"
    assert not (outputs / project_id / "task.lock").exists()
