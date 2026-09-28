from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from slicer.atomic_io import atomic_write_json
from web.backend.job_api import batch_projection
from web.backend.job_store import JobStore, ProgressOwnershipError, ProgressRegressionError
from web.backend.worker import Worker


@pytest.fixture
def running_batch(tmp_path: Path):
    store = JobStore(tmp_path / "auth" / "users.db")
    outputs = tmp_path / "outputs"
    inputs = tmp_path / "inputs"
    items = [
        {"project_id": "project-a", "stage": "batch_import", "drama_id": "1"},
        {"project_id": "project-b", "stage": "batch_import", "drama_id": "2"},
    ]
    job = store.submit("batch_import", items)
    first = store.claim("worker")
    second = store.claim("worker")
    assert first and second
    for item in (first, second):
        project = outputs / item["project_id"]
        project.mkdir(parents=True)
        atomic_write_json(
            project / "state.json",
            {"current_stage": None, "progress": 0, "status": "pending"},
        )
    return store, outputs, inputs, job, first, second


def _update(store: JobStore, item: dict, overall: int, *, stage: str = "copy_missing", stage_progress: int | None = None):
    store.update_business_progress(
        item,
        owner="batch_import",
        stage=stage,
        stage_progress=overall if stage_progress is None else stage_progress,
        overall_progress=overall,
    )


def test_migration_adds_owned_progress_fields(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.db")
    with store.connection() as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(job_items)")}
        version = conn.execute("SELECT max(version) FROM task_schema_versions").fetchone()[0]
    assert {"stage_progress", "progress_owner", "progress_attempt", "progress_message"} <= columns
    assert version == 4


def test_heartbeat_does_not_change_batch_business_progress(running_batch) -> None:
    store, outputs, inputs, _job, first, _second = running_batch
    _update(store, first, 30)
    worker = Worker(store, outputs_root=outputs, input_root=inputs, heartbeat=.01)
    worker.id = "worker"
    finished = threading.Event()
    thread = threading.Thread(target=worker._heartbeat, args=(finished,))
    thread.start()
    try:
        time.sleep(.06)
    finally:
        finished.set()
        thread.join(2)
    current = store.get(first["job_id"])["items"][0]
    assert current["progress"] == 30
    assert current["step"] == "copy_missing"
    assert current["progress_owner"] == "batch_import"
    assert current["heartbeat_at"] is not None


def test_state_json_zero_cannot_overwrite_batch_progress(running_batch) -> None:
    store, outputs, inputs, _job, first, _second = running_batch
    _update(store, first, 30)
    assert json.loads((outputs / first["project_id"] / "state.json").read_text())["progress"] == 0
    worker = Worker(store, outputs_root=outputs, input_root=inputs)
    worker.id = "worker"
    worker.heartbeat_once()
    assert store.get(first["job_id"])["items"][0]["progress"] == 30


def test_overall_progress_rejects_regression_within_attempt(running_batch) -> None:
    store, _outputs, _inputs, _job, first, _second = running_batch
    _update(store, first, 36)
    with pytest.raises(ProgressRegressionError, match="36.*12"):
        _update(store, first, 12)
    assert store.get(first["job_id"])["items"][0]["progress"] == 36


def test_progress_owner_cannot_change_within_attempt(running_batch) -> None:
    store, _outputs, _inputs, _job, first, _second = running_batch
    _update(store, first, 10)
    with pytest.raises(ProgressOwnershipError, match="batch_import"):
        store.update_business_progress(
            first,
            owner="subtitle_pipeline",
            stage="subtitle",
            stage_progress=25,
            overall_progress=25,
        )


def test_subtitle_stage_progress_maps_to_monotonic_batch_overall(running_batch) -> None:
    store, _outputs, _inputs, _job, first, _second = running_batch
    _update(store, first, 40, stage="copy_missing", stage_progress=100)
    _update(store, first, 45, stage="subtitle", stage_progress=0)
    _update(store, first, 68, stage="subtitle", stage_progress=50)
    current = store.get(first["job_id"])["items"][0]
    assert current["progress"] == 68
    assert current["stage_progress"] == 50
    assert current["step"] == "subtitle"


def test_render_stage_cannot_reduce_existing_overall_progress(running_batch) -> None:
    store, _outputs, _inputs, _job, first, _second = running_batch
    _update(store, first, 82, stage="render", stage_progress=0)
    with pytest.raises(ProgressRegressionError):
        _update(store, first, 72, stage="render", stage_progress=30)


def test_two_project_batch_projection_is_monotonic(running_batch) -> None:
    store, _outputs, _inputs, job, first, second = running_batch
    totals = []
    for left, right in ((10, 10), (20, 15), (30, 25)):
        _update(store, first, left)
        _update(store, second, right)
        totals.append(batch_projection(store.get(job["id"]))["overall_progress"])
    assert totals == [10, 18, 28]
    assert totals == sorted(totals)


def test_retry_has_separate_progress_attempt_and_can_reuse_prior_work(running_batch) -> None:
    store, _outputs, _inputs, job, first, _second = running_batch
    _update(store, first, 70)
    store.finish(first, "failed", error=RuntimeError("retry"))
    store.retry(job["id"], first["id"])
    retried = store.claim("worker")
    assert retried["attempt"] == 2
    _update(store, retried, 40)
    current = next(i for i in store.get(job["id"])["items"] if i["id"] == first["id"])
    assert current["progress_attempt"] == 2
    assert current["progress"] == 40


def test_page_projection_uses_database_authority_fields(running_batch) -> None:
    store, _outputs, _inputs, job, first, second = running_batch
    _update(store, first, 30, stage_progress=75)
    _update(store, second, 20, stage_progress=50)
    projection = batch_projection(store.get(job["id"]))
    assert projection["progress"] == projection["overall_progress"] == 25
    assert [item["overall_progress"] for item in projection["results"]] == [30, 20]
    assert [item["stage_progress"] for item in projection["results"]] == [75, 50]


def test_concurrent_batch_updates_and_heartbeat_never_regress(running_batch) -> None:
    store, outputs, inputs, job, first, second = running_batch
    worker = Worker(store, outputs_root=outputs, input_root=inputs, heartbeat=.002)
    worker.id = "worker"
    finished = threading.Event()
    heartbeat = threading.Thread(target=worker._heartbeat, args=(finished,))
    observed: list[int] = []

    def business_updates() -> None:
        for progress in range(10, 61):
            _update(store, first, progress)
            _update(store, second, progress)
            observed.append(batch_projection(store.get(job["id"]))["overall_progress"])

    heartbeat.start()
    updater = threading.Thread(target=business_updates)
    updater.start()
    updater.join(5)
    finished.set()
    heartbeat.join(2)

    assert not updater.is_alive()
    assert observed
    assert observed == sorted(observed)
    assert observed[-1] == 60
