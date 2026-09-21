import json
from pathlib import Path

import pytest

from slicer.state import mark_stage_completed, mark_stage_failed, mark_stage_progress, mark_stage_running


def test_state_transitions_running_to_completed(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"

    running = mark_stage_running(
        state_path,
        drama_id="demo",
        stage="variant",
        message="Generating clip variants",
    )
    assert running.status == "running"
    assert running.current_stage == "variant"
    assert running.progress == 72
    assert running.stages["variant"].status == "running"

    completed = mark_stage_completed(
        state_path,
        drama_id="demo",
        stage="variant",
        message="Generated 3 clip recipe(s)",
        artifacts={"recipes": tmp_path / "clip_recipes.json"},
        metrics={"recipes": 3},
    )

    assert completed.status == "completed"
    assert completed.progress == 82
    assert completed.stages["variant"].status == "completed"
    assert completed.stages["variant"].artifacts["recipes"].endswith("clip_recipes.json")
    assert completed.stages["variant"].metrics["recipes"] == 3
    data = json.loads(state_path.read_text(encoding="utf-8"))
    assert data["drama_id"] == "demo"


def test_state_records_failed_stage(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    mark_stage_running(state_path, drama_id="demo", stage="render", message="Rendering")

    failed = mark_stage_failed(
        state_path,
        drama_id="demo",
        stage="render",
        error="ffmpeg failed",
    )

    assert failed.status == "failed"
    assert failed.current_stage == "render"
    assert failed.stages["render"].status == "failed"
    assert failed.stages["render"].error == "ffmpeg failed"


def test_state_records_stage_internal_progress(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    mark_stage_running(state_path, drama_id="demo", stage="subtitle", message="Preparing")

    progressing = mark_stage_progress(
        state_path,
        drama_id="demo",
        stage="subtitle",
        progress=50,
        message="正在生成字幕 EP11：11/35",
    )

    assert progressing.status == "running"
    assert progressing.current_stage == "subtitle"
    assert progressing.progress == 30
    assert progressing.message == "正在生成字幕 EP11：11/35"
    assert progressing.stages["subtitle"].progress == 50
    assert progressing.stages["subtitle"].message == "正在生成字幕 EP11：11/35"


def test_intermediate_stage_completion_keeps_overall_running(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    mark_stage_running(state_path, drama_id="demo", stage="subtitle", message="Generating")

    state = mark_stage_completed(
        state_path,
        drama_id="demo",
        stage="subtitle",
        message="Subtitle stage complete",
        overall_completed=False,
    )

    assert state.status == "running"
    assert state.stages["subtitle"].status == "completed"
    assert json.loads(state_path.read_text(encoding="utf-8"))["status"] == "running"


def test_failed_atomic_state_replace_keeps_previous_json(tmp_path: Path, monkeypatch) -> None:
    state_path = tmp_path / "state.json"
    original = mark_stage_running(state_path, drama_id="demo", stage="subtitle", message="Original")
    original_payload = json.loads(state_path.read_text(encoding="utf-8"))

    def fail_replace(source, target) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr("slicer.atomic_io.os.replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        mark_stage_completed(
            state_path,
            drama_id="demo",
            stage="subtitle",
            message="Should not replace",
        )

    assert json.loads(state_path.read_text(encoding="utf-8")) == original_payload
    assert original.status == "running"
    assert not list(tmp_path.glob(".state.json.*.tmp"))
