from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from slicer.atomic_io import atomic_write_json
from slicer.models import EpisodeSubtitle, SubtitleLine
from slicer.subtitle_gen.srt_utils import write_srt
from web.backend import job_api, tasks
from web.backend.job_store import JobStore
from web.backend import job_execution
from web.backend.pipeline_progress import (
    FULL_PIPELINE_STAGE_RANGES,
    FULL_PIPELINE_STAGES,
    FullPipelineProgressReporter,
    overall_progress_for,
)


@pytest.fixture
def running_full(tmp_path: Path):
    store = JobStore(tmp_path / "jobs.db")
    job = store.submit("full", [{"project_id": "project-a", "stage": "full", "options": {}}])
    item = store.claim("worker-a")
    assert item
    return store, job, item


def _state(outputs: Path, project_id: str, *, progress: int = 0, status: str = "pending") -> None:
    project = outputs / project_id
    project.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        project / "state.json",
        {
            "drama_id": project_id,
            "status": status,
            "current_stage": "preprocess",
            "progress": progress,
            "message": "state message",
            "stages": {},
        },
    )


def test_stage_ranges_are_contiguous_and_total_one_hundred() -> None:
    assert FULL_PIPELINE_STAGES == (
        "preprocess", "subtitle", "detect", "poster", "coherence", "variant", "render"
    )
    assert FULL_PIPELINE_STAGE_RANGES[FULL_PIPELINE_STAGES[0]].start == 0
    assert FULL_PIPELINE_STAGE_RANGES[FULL_PIPELINE_STAGES[-1]].end == 100
    for left, right in zip(FULL_PIPELINE_STAGES, FULL_PIPELINE_STAGES[1:]):
        assert FULL_PIPELINE_STAGE_RANGES[left].end == FULL_PIPELINE_STAGE_RANGES[right].start


def test_full_pipeline_starts_at_zero(running_full) -> None:
    store, _job, item = running_full
    reporter = FullPipelineProgressReporter(store, item)
    reporter.report("preprocess", 0, "starting")
    current = store.get(item["job_id"])["items"][0]
    assert (current["step"], current["stage_progress"], current["progress"]) == ("preprocess", 0, 0)
    assert current["progress_message"] == "starting"


def test_preprocess_35_items_progress_continuously(running_full) -> None:
    store, _job, item = running_full
    reporter = FullPipelineProgressReporter(store, item)
    values = []
    for completed in range(36):
        values.append(reporter.report_count("preprocess", completed, 35))
    assert values == sorted(values)
    assert len(set(values)) > 10
    assert values[0] == 0
    assert values[-1] == FULL_PIPELINE_STAGE_RANGES["preprocess"].end


def test_preprocess_to_subtitle_does_not_regress(running_full) -> None:
    store, _job, item = running_full
    reporter = FullPipelineProgressReporter(store, item)
    before = reporter.report("preprocess", 100)
    after = reporter.report("subtitle", 0)
    assert after == before


def test_subtitle_items_progress_continuously(running_full) -> None:
    store, _job, item = running_full
    reporter = FullPipelineProgressReporter(store, item)
    reporter.report("preprocess", 100)
    values = [reporter.report_count("subtitle", done, 35) for done in range(36)]
    assert values == sorted(values)
    assert values[-1] == FULL_PIPELINE_STAGE_RANGES["subtitle"].end


def test_resumed_existing_subtitles_count_as_completed(tmp_path: Path, monkeypatch) -> None:
    input_dir = tmp_path / "input"
    video_dir = tmp_path / "videos"
    subtitle_dir = tmp_path / "subtitles"
    for episode in (1, 2):
        video_dir.mkdir(parents=True, exist_ok=True)
        (video_dir / f"ep{episode:02d}.mp4").write_bytes(b"video")
        folder = subtitle_dir / f"ep{episode:02d}"
        lines = [SubtitleLine(index=1, start_ms=0, end_ms=1000, text="ok")]
        write_srt(lines, folder / f"ep{episode:02d}.srt")
        atomic_write_json(
            folder / f"ep{episode:02d}.json",
            EpisodeSubtitle(episode=episode, lines=lines, subtitle_missing=False, subtitle_source="original").model_dump(),
        )
    monkeypatch.setattr(tasks, "_write_generated_subtitle_summary", lambda *args, **kwargs: None)
    observed = []
    tasks._run_subtitle_stage(
        project_id="p",
        input_dir=input_dir,
        video_dir=video_dir,
        subtitle_dir=subtitle_dir,
        work_dir=tmp_path / "work",
        state_path=tmp_path / "state.json",
        config_path=tmp_path / "missing.yaml",
        progress_callback=observed.append,
    )
    assert observed[-1] == 100
    assert any(value == 50 for value in observed)


@pytest.mark.parametrize(
    ("stage", "expected_start", "expected_end"),
    [("detect", 50, 60), ("variant", 72, 82)],
)
def test_discrete_stage_mapping(stage: str, expected_start: int, expected_end: int) -> None:
    assert overall_progress_for(stage, 0) == expected_start
    assert overall_progress_for(stage, 100) == expected_end


def test_render_reports_each_valid_output(tmp_path: Path, monkeypatch) -> None:
    from slicer import render

    recipes = [SimpleNamespace(id=f"r{i}", total_duration_ms=10_000, review_status="auto_pass") for i in range(3)]
    record = SimpleNamespace(
        recipe_id="rendered",
        duration_ms=10_000,
        width=1080,
        height=1920,
        subtitle_count=1,
        segment_count=1,
        model_dump=lambda: {},
        warnings=[],
    )
    monkeypatch.setattr(render, "_load_recipes", lambda _path: recipes)
    monkeypatch.setattr(render, "load_episode_subtitles", lambda _path: [])
    monkeypatch.setattr(render, "_load_video_meta", lambda _path: [])
    monkeypatch.setattr(render, "render_recipe", lambda **kwargs: record)
    observed = []
    result = render.run_render_stage(
        clip_recipes_path=tmp_path / "recipes.json",
        subtitle_dir=tmp_path / "subtitles",
        video_meta_path=tmp_path / "meta.json",
        output_dir=tmp_path / "out",
        settings=render.RenderSettings(),
        target_clip_count=3,
        progress_callback=lambda done, total: observed.append((done, total)),
    )
    assert len(result.rendered) == 3
    assert observed == [(0, 3), (1, 3), (2, 3), (3, 3)]


def test_full_pipeline_finishes_strictly_at_100(running_full) -> None:
    store, _job, item = running_full
    reporter = FullPipelineProgressReporter(store, item)
    for stage in FULL_PIPELINE_STAGES:
        reporter.report(stage, 0)
        reporter.report(stage, 100)
    current = store.get(item["job_id"])["items"][0]
    assert current["progress"] == current["stage_progress"] == 100


def test_all_stage_progress_is_monotonic(running_full) -> None:
    store, _job, item = running_full
    reporter = FullPipelineProgressReporter(store, item)
    values = [reporter.report(stage, percent) for stage in FULL_PIPELINE_STAGES for percent in (0, 25, 50, 75, 100)]
    assert values == sorted(values)


def test_project_status_prefers_active_job_over_zero_state(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.db")
    outputs = tmp_path / "outputs"
    _state(outputs, "p", progress=0)
    job = store.submit("full", [{"project_id": "p", "stage": "full", "options": {}}])
    item = store.claim("worker")
    FullPipelineProgressReporter(store, item).report("subtitle", 50, "18/35 subtitles")
    status = job_api.project_status(store, "p", outputs)
    assert status["progress"] == status["overall_progress"] == 35
    assert status["stage_progress"] == 50
    assert status["current_stage"] == "subtitle"
    assert status["message"] == "18/35 subtitles"
    assert status["job_id"] == job["id"]


def test_project_status_falls_back_to_state_without_active_job(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.db")
    outputs = tmp_path / "outputs"
    _state(outputs, "p", progress=100, status="completed")
    status = job_api.project_status(store, "p", outputs)
    assert status["progress"] == 100
    assert status["status"] == "completed"
    assert status["progress_source"] == "state"


def test_historical_failed_job_does_not_override_running_job(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.db")
    outputs = tmp_path / "outputs"
    _state(outputs, "p")
    old = store.submit("full", [{"project_id": "p", "stage": "full", "options": {}}])
    old_item = store.claim("old")
    store.finish(old_item, "failed", error=RuntimeError("old failure"))
    current = store.submit("full", [{"project_id": "p", "stage": "full", "options": {}}])
    current_item = store.claim("new")
    FullPipelineProgressReporter(store, current_item).report("preprocess", 50)
    status = job_api.project_status(store, "p", outputs)
    history = job_api.project_tasks(store, "p", outputs)["history"]
    assert status["status"] == "running"
    assert status["job_id"] == current["id"]
    assert next(row for row in history if row["job_id"] == old["id"])["history_label"] == "历史失败"


def test_historical_failed_job_does_not_override_later_completed_job(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.db")
    outputs = tmp_path / "outputs"
    _state(outputs, "p", progress=100, status="completed")
    old = store.submit("full", [{"project_id": "p", "stage": "full", "options": {}}])
    store.finish(store.claim("old"), "failed", error=RuntimeError("old failure"))
    latest = store.submit("full", [{"project_id": "p", "stage": "full", "options": {}}])
    store.finish(store.claim("new"), "completed", result={"ok": True})
    status = job_api.project_status(store, "p", outputs)
    history = job_api.project_tasks(store, "p", outputs)["history"]
    assert status["status"] == "completed"
    assert history[0]["job_id"] == latest["id"]
    assert history[0]["is_current"] is True
    assert next(row for row in history if row["job_id"] == old["id"])["is_current"] is False


def test_two_projects_keep_independent_progress(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.db")
    first = store.submit("full", [{"project_id": "a", "stage": "full", "options": {}}])
    second = store.submit("full", [{"project_id": "b", "stage": "full", "options": {}}])
    first_item = store.claim("worker")
    second_item = store.claim("worker")
    FullPipelineProgressReporter(store, first_item).report("subtitle", 50)
    FullPipelineProgressReporter(store, second_item).report("preprocess", 50)
    assert store.get(first["id"])["items"][0]["progress"] == 35
    assert store.get(second["id"])["items"][0]["progress"] == 10


def test_page_average_is_monotonic_for_two_projects(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.db")
    job = store.submit("full", [
        {"project_id": "a", "stage": "full", "options": {}},
        {"project_id": "b", "stage": "full", "options": {}},
    ])
    first, second = store.claim("worker"), store.claim("worker")
    left, right = FullPipelineProgressReporter(store, first), FullPipelineProgressReporter(store, second)
    totals = []
    for progress in (10, 40, 80, 100):
        left.report("preprocess", progress)
        right.report("preprocess", progress)
        totals.append(job_api.batch_projection(store.get(job["id"]))["overall_progress"])
    assert totals == sorted(totals)


def test_controlled_full_pipeline_reports_real_stage_order(tmp_path: Path, monkeypatch) -> None:
    observed = []
    expected = list(FULL_PIPELINE_STAGES)

    def fake_stage(stage):
        def run(**kwargs):
            callback = kwargs.get("progress_callback")
            assert callback
            callback(0)
            callback(100)
            observed.append(stage)
        return run

    for stage in expected:
        monkeypatch.setattr(tasks, f"_run_{stage}_stage", fake_stage(stage))
    monkeypatch.setattr(tasks, "_prepare_project_rule_files", lambda **kwargs: {
        "hook_rules_path": tmp_path / "hooks.yaml",
        "breakpoint_rules_path": tmp_path / "breakpoints.yaml",
    })
    progress = []
    tasks.run_full_pipeline_job(
        project_id="p",
        input_root=tmp_path / "inputs",
        outputs_root=tmp_path / "outputs",
        progress_callback=lambda stage, percent, message=None: progress.append(overall_progress_for(stage, percent)),
    )
    assert observed == expected
    assert progress == sorted(progress)
    assert progress[-1] == 100


def test_job_execution_wires_full_pipeline_reporter(running_full, tmp_path: Path, monkeypatch) -> None:
    store, _job, item = running_full

    def controlled_handler(**kwargs):
        callback = kwargs["progress_callback"]
        for stage in FULL_PIPELINE_STAGES:
            callback(stage, 0, f"{stage} started")
            callback(stage, 100, f"{stage} completed")

    monkeypatch.setattr(tasks, "run_full_pipeline_job", controlled_handler)
    monkeypatch.setattr(job_execution, "validate_subtitles", lambda *args, **kwargs: {"validation_status": "passed"})
    result = job_execution.execute(item, store, tmp_path / "outputs", tmp_path / "inputs")
    current = store.get(item["job_id"])["items"][0]
    assert result["validation_status"] == "passed"
    assert current["step"] == "render"
    assert current["progress"] == current["stage_progress"] == 100
    assert current["progress_message"] == "render completed"
