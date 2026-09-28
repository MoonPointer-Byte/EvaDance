from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from slicer.atomic_io import atomic_write_json
from web.backend import job_api, services
from web.backend.app import create_app
from web.backend.job_store import JobStore


def _project(outputs: Path, inputs: Path, project_id: str, *, progress: int = 0, status: str = "pending") -> None:
    project = outputs / project_id
    project.mkdir(parents=True, exist_ok=True)
    (inputs / project_id).mkdir(parents=True, exist_ok=True)
    atomic_write_json(project / "project_meta.json", {"id": project_id, "name": project_id})
    atomic_write_json(project / "state.json", {
        "drama_id": project_id,
        "status": status,
        "current_stage": "preprocess",
        "progress": progress,
        "message": "state fallback",
        "stages": {},
    })


def _running_item(store: JobStore, project_id: str, *, job_type: str = "full", worker: str = "worker"):
    payload = {"project_id": project_id, "stage": job_type, "options": {}}
    if job_type == "batch_import":
        payload["drama_id"] = project_id
    job = store.submit(job_type, [payload])
    item = store.claim(worker)
    assert item
    return job, item


def _write_progress(store: JobStore, item: dict, *, overall: int, stage_progress: int = 39) -> None:
    store.update_business_progress(
        item,
        owner="batch_import" if item["job_type"] == "batch_import" else "full_pipeline",
        stage="copy_missing" if item["job_type"] == "batch_import" else "preprocess",
        stage_progress=stage_progress,
        overall_progress=overall,
        message=f"overall {overall}",
    )


@pytest.fixture
def runtime(tmp_path: Path):
    outputs, inputs = tmp_path / "outputs", tmp_path / "inputs"
    store = JobStore(tmp_path / "jobs.db")
    _project(outputs, inputs, "project-a")
    return store, outputs, inputs


def test_active_job_overall_overrides_zero_state_in_project_list(runtime) -> None:
    store, outputs, _inputs = runtime
    _job, item = _running_item(store, "project-a")
    _write_progress(store, item, overall=22)
    status = job_api.get_project_runtime_status(store, "project-a", outputs)
    assert status["progress"] == status["overall_progress"] == 22
    assert status["progress_source"] == "job_db"


def test_active_job_overall_overrides_zero_state_in_project_detail(runtime) -> None:
    store, outputs, _inputs = runtime
    _job, item = _running_item(store, "project-a")
    _write_progress(store, item, overall=22)
    assert job_api.project_status(store, "project-a", outputs)["overall_progress"] == 22


def test_historical_failure_does_not_override_current_running(runtime) -> None:
    store, outputs, _inputs = runtime
    _old, failed = _running_item(store, "project-a", worker="old")
    store.finish(failed, "failed", error=RuntimeError("historical"))
    _current, running = _running_item(store, "project-a", worker="new")
    _write_progress(store, running, overall=35)
    status = job_api.get_project_runtime_status(store, "project-a", outputs)
    assert (status["status"], status["overall_progress"]) == ("running", 35)


def test_historical_completed_does_not_override_current_running(runtime) -> None:
    store, outputs, _inputs = runtime
    _old, completed = _running_item(store, "project-a", worker="old")
    store.finish(completed, "completed")
    _current, running = _running_item(store, "project-a", worker="new")
    _write_progress(store, running, overall=20)
    status = job_api.get_project_runtime_status(store, "project-a", outputs)
    assert (status["status"], status["overall_progress"]) == ("running", 20)


def test_no_active_job_falls_back_to_project_state(runtime) -> None:
    store, outputs, _inputs = runtime
    atomic_write_json(outputs / "project-a" / "state.json", {
        "drama_id": "project-a", "status": "completed", "current_stage": "render",
        "progress": 100, "message": "done", "stages": {},
    })
    status = job_api.get_project_runtime_status(store, "project-a", outputs)
    assert (status["status"], status["overall_progress"], status["progress_source"]) == ("completed", 100, "state")


def test_batch_items_expose_independent_project_progress(tmp_path: Path) -> None:
    outputs, inputs = tmp_path / "outputs", tmp_path / "inputs"
    store = JobStore(tmp_path / "jobs.db")
    for project_id in ("project-a", "project-b"):
        _project(outputs, inputs, project_id)
    job = store.submit("batch_import", [
        {"project_id": "project-a", "stage": "batch_import", "drama_id": "a"},
        {"project_id": "project-b", "stage": "batch_import", "drama_id": "b"},
    ])
    first, second = store.claim("worker"), store.claim("worker")
    _write_progress(store, first, overall=20)
    _write_progress(store, second, overall=60)
    assert job_api.get_project_runtime_status(store, "project-a", outputs)["overall_progress"] == 20
    assert job_api.get_project_runtime_status(store, "project-b", outputs)["overall_progress"] == 60
    assert job_api.batch_projection(store.get(job["id"]))["overall_progress"] == 40


def test_selected_project_uses_item_overall_not_batch_average(runtime) -> None:
    store, outputs, _inputs = runtime
    _job, item = _running_item(store, "project-a", job_type="batch_import")
    _write_progress(store, item, overall=20)
    status = job_api.project_status(store, "project-a", outputs)
    assert status["overall_progress"] == 20


def test_batch_projection_item_matches_project_runtime_status(runtime) -> None:
    store, outputs, _inputs = runtime
    job, item = _running_item(store, "project-a", job_type="batch_import")
    _write_progress(store, item, overall=22)
    batch_item = job_api.batch_projection(store.get(job["id"]))["results"][0]
    project = job_api.get_project_runtime_status(store, "project-a", outputs)
    assert batch_item["overall_progress"] == project["overall_progress"] == 22


def test_stage_progress_never_replaces_project_overall(runtime) -> None:
    store, outputs, _inputs = runtime
    _job, item = _running_item(store, "project-a")
    _write_progress(store, item, overall=30, stage_progress=80)
    status = job_api.get_project_runtime_status(store, "project-a", outputs)
    assert status["progress"] == status["overall_progress"] == 30
    assert status["stage_progress"] == 80


def test_active_item_without_overall_progress_is_diagnostic(runtime) -> None:
    _store, outputs, _inputs = runtime

    class BrokenStore:
        def list(self, project_id=None, *, limit=100):
            return [{
                "id": "job", "created_at": 1, "status": "running", "job_type": "full",
                "items": [{"id": "item", "project_id": project_id, "status": "running", "step": "preprocess"}],
            }]

    with pytest.raises(RuntimeError, match="missing overall_progress"):
        job_api.get_project_runtime_status(BrokenStore(), "project-a", outputs)


def test_completed_job_uses_final_project_state_after_reload(runtime) -> None:
    store, outputs, _inputs = runtime
    _job, item = _running_item(store, "project-a")
    _write_progress(store, item, overall=95)
    atomic_write_json(outputs / "project-a" / "state.json", {
        "drama_id": "project-a", "status": "completed", "current_stage": "render",
        "progress": 45, "message": "done", "stages": {},
    })
    store.finish(item, "completed")
    reloaded = JobStore(store.path)
    status = job_api.get_project_runtime_status(reloaded, "project-a", outputs)
    assert status["overall_progress"] == 100
    assert status["progress_source"] == "state_with_terminal_job"


def test_three_api_surfaces_share_item_overall_progress(tmp_path: Path) -> None:
    outputs, inputs, auth = tmp_path / "outputs", tmp_path / "inputs", tmp_path / "auth.db"
    app = create_app(outputs_root=outputs, input_root=inputs, auth_db_path=auth)
    client = TestClient(app)
    assert client.post("/api/auth/login", json={"username": "LW", "password": "123456"}).status_code == 200
    _project(outputs, inputs, "project-a")
    job, item = _running_item(app.state.job_store, "project-a", job_type="batch_import")

    for expected in (22, 40):
        _write_progress(app.state.job_store, item, overall=expected)
        listed = next(p for p in client.get("/api/projects").json()["projects"] if p["id"] == "project-a")
        detail = client.get("/api/projects/project-a/status").json()
        batch = client.get(f"/api/projects/batch-import/{job['id']}").json()["job"]["results"][0]
        assert listed["overall_progress"] == expected
        assert detail["overall_progress"] == expected
        assert batch["overall_progress"] == expected
