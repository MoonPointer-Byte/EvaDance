import json
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from web.backend.services import (
    adjust_clip_timing,
    acquire_project_task_lock,
    add_workbench_rule_library,
    create_project,
    batch_set_clip_review,
    build_project_diagnostics_zip,
    build_review_list_csv,
    export_approved_clips,
    finish_project_task_record,
    get_project_review,
    get_project_pairing,
    ClipNotFoundError,
    ProjectNotFoundError,
    get_rule_library,
    get_project_status,
    get_project_tasks,
    get_workbench_rule_libraries,
    initialize_workbench_rule_libraries,
    update_workbench_rule_library,
    apply_workbench_rule_library,
    list_project_clips,
    list_projects,
    resolve_clip_path,
    resolve_clip_preview_path,
    resolve_approved_export_path,
    release_project_task_lock,
    request_project_task_pause,
    save_uploaded_file,
    set_clip_review,
    is_project_task_pause_requested,
    update_llm_settings,
    update_rule_file,
)


def test_web_services_list_project_status_and_clips(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outputs = tmp_path / "outputs"
    project = outputs / "demo"
    clips_dir = project / "clips"
    detect_dir = project / "detect"
    coherence_dir = project / "coherence"
    clips_dir.mkdir(parents=True)
    detect_dir.mkdir(parents=True)
    coherence_dir.mkdir(parents=True)
    clip_path = clips_dir / "clip_one.mp4"
    clip_path.write_bytes(b"fake video")
    (project / "state.json").write_text(
        json.dumps(
            {
                "drama_id": "demo",
                "status": "completed",
                "current_stage": "render",
                "progress": 100,
                "message": "Rendered 1 clip(s)",
                "created_at": "2026-07-06T00:00:00+00:00",
                "updated_at": "2026-07-06T00:00:01+00:00",
                "stages": {},
            }
        ),
        encoding="utf-8",
    )
    (project / "render_manifest.json").write_text(
        json.dumps(
            [
                {
                    "recipe_id": "recipe_one",
                    "output_path": str(clip_path),
                    "duration_ms": 1234,
                    "width": 720,
                    "height": 1280,
                    "subtitle_count": 0,
                    "segment_count": 1,
                    "status": "rendered",
                    "warnings": [],
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    projects = list_projects(outputs)
    assert projects[0]["id"] == "demo"
    assert projects[0]["clip_count"] == 1
    status = get_project_status("demo", outputs)
    assert status["progress"] == 100
    clips = list_project_clips("demo", outputs)
    assert clips[0]["id"] == "clip_one"
    assert clips[0]["download_url"] == "/api/projects/demo/clips/clip_one/download"
    assert clips[0]["preview_url"] == "/api/projects/demo/clips/clip_one/preview"
    assert resolve_clip_path("demo", "clip_one", outputs) == clip_path
    assert resolve_clip_path("demo", "recipe_one", outputs) == clip_path


def test_web_services_missing_project_and_clip_errors(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    project = outputs / "demo"
    project.mkdir(parents=True)
    (project / "render_manifest.json").write_text("[]", encoding="utf-8")

    with pytest.raises(ProjectNotFoundError):
        get_project_status("missing", outputs)
    with pytest.raises(ProjectNotFoundError):
        get_project_status("../demo", outputs)
    with pytest.raises(ClipNotFoundError):
        resolve_clip_path("demo", "missing", outputs)


def test_web_services_create_upload_and_pair_inputs(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"

    project = create_project(name="My Drama", outputs_root=outputs, input_root=input_root)

    assert project["id"] == "my_drama"
    assert (outputs / "my_drama" / "state.json").exists()
    assert (input_root / "my_drama").exists()

    save_uploaded_file(
        project_id="my_drama",
        filename="../ep01.mp4",
        fileobj=BytesIO(b"video"),
        input_root=input_root,
    )
    save_uploaded_file(
        project_id="my_drama",
        filename="ep01.srt",
        fileobj=BytesIO(b"1\n"),
        input_root=input_root,
    )
    save_uploaded_file(
        project_id="my_drama",
        filename="notes.txt",
        fileobj=BytesIO(b"note"),
        input_root=input_root,
    )

    pairing = get_project_pairing("my_drama", input_root)

    assert len(pairing["episodes"]) == 1
    episode = pairing["episodes"][0]
    assert episode["episode"] == 1
    assert episode["video"] == "ep01.mp4"
    assert episode["srt"] == "ep01.srt"
    assert episode["srt_source"] == "uploaded"
    assert episode["video_present"] is True
    assert episode["srt_present"] is True
    assert episode["uploaded_srt"] == "ep01.srt"
    assert episode["generated_srt"] is None
    assert pairing["unpaired_files"] == ["notes.txt"]


def test_web_services_pairs_numeric_only_episode_filenames(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"

    project = create_project(name="Numbered Drama", outputs_root=outputs, input_root=input_root)

    save_uploaded_file(
        project_id=project["id"],
        filename="1.mp4",
        fileobj=BytesIO(b"video"),
        input_root=input_root,
    )
    save_uploaded_file(
        project_id=project["id"],
        filename="1.srt",
        fileobj=BytesIO(b"1\n"),
        input_root=input_root,
    )

    pairing = get_project_pairing(project["id"], input_root, outputs)

    assert pairing["summary"]["video_count"] == 1
    assert pairing["summary"]["srt_count"] == 1
    assert pairing["episodes"][0]["episode"] == 1
    assert pairing["episodes"][0]["video"] == "1.mp4"
    assert pairing["episodes"][0]["srt"] == "1.srt"


def test_web_services_workbench_rule_library_save_and_apply(tmp_path: Path) -> None:
    config = tmp_path / "config"
    rules_root = config / "rules"
    rules_root.mkdir(parents=True)
    (rules_root / "hook_rules.yaml").write_text("patterns: {}\n", encoding="utf-8")
    (rules_root / "breakpoint_rules.yaml").write_text("patterns: {}\n", encoding="utf-8")
    library_path = config / "rule_libraries.json"

    initialize_workbench_rule_libraries(library_path=library_path, rules_root=rules_root)
    payload = get_workbench_rule_libraries(library_path=library_path, rules_root=rules_root)
    assert [item["id"] for item in payload["libraries"]] == ["rule_1"]

    payload = add_workbench_rule_library(name="爆点规则", library_path=library_path)
    rule_id = payload["libraries"][1]["id"]

    updated = update_workbench_rule_library(
        library_id=rule_id,
        library_path=library_path,
        payload={
            "name": "爆点规则",
            "hook": {"5": ["betray"], "4": ["secret"], "3": [], "2": [], "1": []},
            "breakpoint": {"5": ["drop the gun"], "4": [], "3": ["truth"], "2": ["wait"], "1": ["look"]},
        },
    )
    assert updated["name"] == "爆点规则"

    applied = apply_workbench_rule_library(library_id=rule_id, library_path=library_path, rules_root=rules_root)
    assert applied["hook"]["patterns"]["emotion"]["keywords"] == ["betray"]
    assert applied["hook"]["patterns"]["identity"]["keywords"] == ["secret"]
    assert applied["breakpoint"]["patterns"]["sudden_action"]["keywords"] == ["drop the gun"]
    assert applied["breakpoint"]["patterns"]["relation_shift"]["star"] == 2
    assert applied["breakpoint"]["patterns"]["relation_shift"]["keywords"] == ["wait"]
    assert applied["breakpoint"]["patterns"]["relation_shift"]["keyword_groups"] == {"1": ["look"]}


def test_web_services_rejects_empty_breakpoint_rule_library_apply(tmp_path: Path) -> None:
    config = tmp_path / "config"
    rules_root = config / "rules"
    rules_root.mkdir(parents=True)
    (rules_root / "hook_rules.yaml").write_text("patterns: {}\n", encoding="utf-8")
    (rules_root / "breakpoint_rules.yaml").write_text("patterns: {}\n", encoding="utf-8")
    library_path = config / "rule_libraries.json"

    initialize_workbench_rule_libraries(library_path=library_path, rules_root=rules_root)
    payload = add_workbench_rule_library(name="空规则", library_path=library_path)
    rule_id = payload["libraries"][1]["id"]
    update_workbench_rule_library(
        library_id=rule_id,
        library_path=library_path,
        payload={
            "name": "空规则",
            "hook": {"5": ["danger"], "4": [], "3": [], "2": [], "1": []},
            "breakpoint": {"5": [], "4": [], "3": [], "2": [], "1": []},
        },
    )

    with pytest.raises(ValueError, match="Selected rule library has no breakpoint keywords"):
        apply_workbench_rule_library(library_id=rule_id, library_path=library_path, rules_root=rules_root)


def test_web_services_refresh_clip_lock_marks_detect_stage(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = create_project(name="Refresh Lock", outputs_root=outputs, input_root=input_root)

    lock = acquire_project_task_lock(
        project_id=project["id"],
        stage="refresh_clips",
        outputs_root=outputs,
    )
    state = json.loads((outputs / project["id"] / "state.json").read_text(encoding="utf-8"))

    assert lock["stage"] == "refresh_clips"
    assert state["status"] == "running"
    assert state["current_stage"] == "detect"
    assert state["message"] == "Queued clip refresh"

    release_project_task_lock(project_id=project["id"], task_id=lock["task_id"], outputs_root=outputs)
    assert not (outputs / project["id"] / "task.lock").exists()


def test_web_services_task_history_records_completion(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = create_project(name="Task History", outputs_root=outputs, input_root=input_root)

    lock = acquire_project_task_lock(project_id=project["id"], stage="full", outputs_root=outputs)
    running = get_project_tasks(project["id"], outputs)

    assert running["current"]["task_id"] == lock["task_id"]
    assert running["history"][0]["status"] == "running"
    assert running["history"][0]["stage"] == "full"

    finish_project_task_record(
        project_id=project["id"],
        task_id=lock["task_id"],
        status="completed",
        outputs_root=outputs,
    )
    completed = get_project_tasks(project["id"], outputs)

    assert completed["history"][0]["status"] == "completed"
    assert completed["history"][0]["finished_at"]
    assert completed["history"][0]["error"] is None
    release_project_task_lock(project_id=project["id"], task_id=lock["task_id"], outputs_root=outputs)


def test_web_services_task_pause_request_marks_current_and_cleans_up(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = create_project(name="Pause Task", outputs_root=outputs, input_root=input_root)

    lock = acquire_project_task_lock(project_id=project["id"], stage="preprocess", outputs_root=outputs)
    paused = request_project_task_pause(project["id"], outputs_root=outputs)
    tasks = get_project_tasks(project["id"], outputs)

    assert paused["pause_requested"] is True
    assert is_project_task_pause_requested(project_id=project["id"], task_id=lock["task_id"], outputs_root=outputs)
    assert tasks["current"]["pause_requested"] is True

    finish_project_task_record(
        project_id=project["id"],
        task_id=lock["task_id"],
        status="paused",
        error="Paused by user",
        outputs_root=outputs,
    )
    release_project_task_lock(project_id=project["id"], task_id=lock["task_id"], outputs_root=outputs)

    assert not (outputs / project["id"] / "task.lock").exists()
    assert not (outputs / project["id"] / "task_control.json").exists()
    completed = get_project_tasks(project["id"], outputs)
    assert completed["history"][0]["status"] == "paused"


def test_web_services_current_task_prefers_live_state_message(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = create_project(name="Live Progress", outputs_root=outputs, input_root=input_root)

    lock = acquire_project_task_lock(project_id=project["id"], stage="subtitle", outputs_root=outputs)
    state_path = outputs / project["id"] / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["progress"] = 24
    state["message"] = "正在生成字幕 EP11：11/35"
    state["updated_at"] = "2026-07-13T05:00:00+00:00"
    state_path.write_text(json.dumps(state), encoding="utf-8")

    tasks = get_project_tasks(project["id"], outputs)

    assert tasks["current"]["task_id"] == lock["task_id"]
    assert tasks["current"]["progress"] == 24
    assert tasks["current"]["message"] == "正在生成字幕 EP11：11/35"
    assert tasks["current"]["updated_at"] == "2026-07-13T05:00:00+00:00"

    release_project_task_lock(project_id=project["id"], task_id=lock["task_id"], outputs_root=outputs)


def test_web_services_build_project_diagnostics_zip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outputs = tmp_path / "outputs"
    input_root = tmp_path / "data" / "input"
    project = create_project(name="Demo Diagnostics", outputs_root=outputs, input_root=input_root)
    project_dir = outputs / project["id"]
    (project_dir / "detect").mkdir()
    (project_dir / "clips").mkdir()
    (project_dir / "exports").mkdir()
    (project_dir / "detect" / "hook_candidates.json").write_text("[{\"id\":\"hook_one\"}]\n", encoding="utf-8")
    (project_dir / "clips" / "clip_one.mp4").write_bytes(b"video")
    (project_dir / "exports" / "old.zip").write_bytes(b"zip")
    (outputs / "demo_diagnostics_run_report.md").write_text("# Run report\n", encoding="utf-8")
    (tmp_path / "config" / "rules").mkdir(parents=True)
    (tmp_path / "config" / "rules" / "hook_rules.yaml").write_text("patterns: {}\n", encoding="utf-8")
    (tmp_path / "config" / "local_settings.json").write_text("{\"llm\":{\"api_key\":\"secret\"}}\n", encoding="utf-8")
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "uvicorn_8080.log").write_text("server started\n", encoding="utf-8")
    monkeypatch.setenv("EVA_BACKEND_LOG", str(tmp_path / "work" / "uvicorn_8080.log"))
    monkeypatch.chdir(tmp_path)

    exported = build_project_diagnostics_zip(project["id"], outputs)
    with zipfile.ZipFile(BytesIO(exported["content"])) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("diagnostics_manifest.json"))

    assert exported["filename"] == "demo_diagnostics_diagnostics.zip"
    assert "project/state.json" in names
    assert "project/detect/hook_candidates.json" in names
    assert "reports/demo_diagnostics_run_report.md" in names
    assert "config/rules/hook_rules.yaml" in names
    assert "server/uvicorn_8080.log" in names
    assert "config/local_settings.json" not in names
    assert "project/clips/clip_one.mp4" not in names
    assert "project/exports/old.zip" not in names
    assert manifest["project_id"] == project["id"]
    assert manifest["count"] == exported["count"]


def test_web_services_llm_settings_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    local_settings_path = tmp_path / "config" / "local_settings.json"

    saved = update_llm_settings(
        api_key="sk-local-secret",
        base_url="https://llm.example/v1/",
        model="demo-model",
        local_settings_path=local_settings_path,
    )

    assert saved["configured"] is True
    assert saved["masked_key"] == "sk-l...cret"
    assert saved["base_url"] == "https://llm.example/v1"
    assert saved["model"] == "demo-model"
    assert "api_key" not in saved

    cleared = update_llm_settings(clear_api_key=True, local_settings_path=local_settings_path)
    stored = json.loads(local_settings_path.read_text(encoding="utf-8"))
    assert cleared["configured"] is False
    assert "api_key" not in stored["llm"]


def test_web_services_rule_library_round_trip(tmp_path: Path) -> None:
    rules_root = tmp_path / "config" / "rules"
    payload = {
        "patterns": {
            "emotion": {"star": 5, "keywords": ["dead", "dead", "betray"], "false_positive": ["phone is dead"]},
            "supernatural": {"star": 5, "keywords": ["reborn"]},
            "identity": {"star": 4, "keywords": ["princess"]},
            "visual": {"star": 4, "silence_gap_ms": 2500, "needs_visual_confirm": True},
            "suspense": {"star": 3, "keywords": ["truth"], "ellipsis_patterns": ["?"]},
        },
        "strong_tension_keywords": ["gun", "gun", "war"],
        "weak_tension_keywords": ["sorry"],
    }

    saved = update_rule_file(kind="hook", payload=payload, rules_root=rules_root)
    library = get_rule_library(rules_root)

    assert saved["patterns"]["emotion"]["keywords"] == ["dead", "betray"]
    assert library["hook"]["patterns"]["visual"]["silence_gap_ms"] == 2500
    assert (rules_root / "hook_rules.yaml").exists()

    with pytest.raises(ValueError):
        update_rule_file(kind="hook", payload={**payload, "patterns": {"unsupported": {}}}, rules_root=rules_root)

    bad_star = {**payload, "patterns": {**payload["patterns"], "emotion": {"star": 9, "keywords": []}}}
    with pytest.raises(ValueError):
        update_rule_file(kind="hook", payload=bad_star, rules_root=rules_root)


def test_web_services_review_queue_and_decisions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outputs = tmp_path / "outputs"
    project = outputs / "demo"
    clips_dir = project / "clips"
    detect_dir = project / "detect"
    coherence_dir = project / "coherence"
    clips_dir.mkdir(parents=True)
    detect_dir.mkdir(parents=True)
    coherence_dir.mkdir(parents=True)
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
                        "hook_id": "hook_one",
                        "breakpoint_id": "bp_one",
                        "method": "straight",
                        "priority_score": 18.5,
                        "coherence_score": 7,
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
    (detect_dir / "hook_candidates.json").write_text(
        json.dumps(
            [
                {
                    "id": "hook_one",
                    "episode": 1,
                    "time_ms": 0,
                    "pattern": "emotion",
                    "matched_keywords": ["betray"],
                    "hook_text": "You betrayed me.",
                    "followup_text": "Get out.",
                    "followup_tension": "strong",
                    "star": 5,
                    "needs_visual_confirm": False,
                    "risk_flags": [],
                }
            ]
        ),
        encoding="utf-8",
    )
    (detect_dir / "breakpoint_candidates.json").write_text(
        json.dumps(
            [
                {
                    "id": "bp_one",
                    "episode": 1,
                    "time_ms": 1200,
                    "pattern": "suspense_reveal",
                    "matched_keywords": ["truth"],
                    "breakpoint_text": "The truth is...",
                    "star": 4,
                    "risk_flags": ["manual_breakpoint_review"],
                }
            ]
        ),
        encoding="utf-8",
    )
    (coherence_dir / "coherence_checks.json").write_text(
        json.dumps(
            [
                {
                    "id": "coh_ep01_to_ep01",
                    "hook_episode": 1,
                    "breakpoint_episode": 1,
                    "episode_span": 0,
                    "coherence_score": 10,
                    "coherence_factor": 1.0,
                    "method": "single_episode",
                    "review_status": "auto_pass",
                    "review_reasons": [],
                    "shared_characters": [],
                    "shared_keywords": ["truth"],
                    "evidence": "Single-episode clip; no cross-episode continuity risk.",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    review = get_project_review("demo", outputs)
    assert review["counts"]["needs_review"] == 1
    assert review["items"][0]["review_status"] == "needs_review"
    assert review["items"][0]["priority_score"] == 18.5
    assert review["items"][0]["signals"]["hook"]["star"] == 5
    assert review["items"][0]["signals"]["breakpoint"]["pattern"] == "suspense_reveal"
    assert review["items"][0]["signals"]["coherence"]["score"] == 10
    assert "cross_episode" in review["items"][0]["signals"]["risk_flags"]
    assert "manual_breakpoint_review" in review["items"][0]["signals"]["risk_flags"]
    assert review["facets"]["has_risk"] == 1
    assert review["facets"]["high_risk"] == 1
    assert review["facets"]["risk_flags"]["cross_episode"] == 1
    assert review["facets"]["hook_patterns"]["emotion"] == 1
    assert review["facets"]["breakpoint_patterns"]["suspense_reveal"] == 1

    exported_list = build_review_list_csv(
        "demo",
        outputs,
        status="needs_review",
        risk="high_risk",
        hook="emotion",
        breakpoint="suspense_reveal",
    )
    assert exported_list["count"] == 1
    assert exported_list["filename"] == "demo_review_list_needs_review_high_risk_emotion_suspense_reveal.csv"
    assert exported_list["content"].startswith("\ufeff成片ID,方案ID,审核状态")
    assert "You betrayed me." in exported_list["content"]
    assert "EP01 00:00.000-00:01.200" in exported_list["content"]

    decision = set_clip_review(
        project_id="demo",
        clip_id="clip_one",
        status="approved",
        note="good",
        outputs_root=outputs,
    )
    assert decision["status"] == "approved"
    assert (project / "review_decisions.json").exists()
    assert get_project_review("demo", outputs)["counts"]["approved"] == 1

    batch = batch_set_clip_review(
        project_id="demo",
        clip_ids=["clip_one"],
        status="rejected",
        outputs_root=outputs,
    )
    assert batch["count"] == 1
    assert get_project_review("demo", outputs)["items"][0]["review_status"] == "rejected"

    with pytest.raises(ValueError):
        set_clip_review(project_id="demo", clip_id="clip_one", status="maybe", outputs_root=outputs)


def test_web_services_export_approved_clips(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outputs = tmp_path / "outputs"
    project = outputs / "demo"
    clips_dir = project / "clips"
    clips_dir.mkdir(parents=True)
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
                        "priority_score": 18.5,
                        "coherence_score": 7,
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
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ValueError):
        export_approved_clips("demo", outputs)

    set_clip_review(project_id="demo", clip_id="clip_one", status="approved", outputs_root=outputs)
    exported = export_approved_clips("demo", outputs)
    zip_path = Path(exported["zip_path"])

    assert exported["count"] == 1
    assert resolve_approved_export_path("demo", outputs) == zip_path
    with zipfile.ZipFile(zip_path) as archive:
        names = set(archive.namelist())
    assert "approved_manifest.json" in names
    assert any(name.endswith("clip_one.mp4") for name in names)


def test_web_services_resolve_clip_preview_generates_and_reuses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outputs = tmp_path / "outputs"
    project = outputs / "demo"
    clips_dir = project / "clips"
    clips_dir.mkdir(parents=True)
    clip_path = clips_dir / "clip one.mp4"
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
    calls: list[list[str]] = []

    def fake_run_preview_command(command: list[str], **_kwargs) -> None:
        calls.append(command)
        Path(command[-1]).write_bytes(b"preview")

    monkeypatch.setattr("web.backend.services._run_preview_command", fake_run_preview_command)
    monkeypatch.chdir(tmp_path)

    preview_path = resolve_clip_preview_path("demo", "clip one", outputs)
    assert preview_path == project / "previews" / "clip_one_360p.mp4"
    assert preview_path.read_bytes() == b"preview"
    assert Path(calls[0][0]).name == "ffmpeg"
    assert str(clip_path) in calls[0]
    assert str(preview_path) == calls[0][-1]

    reused_path = resolve_clip_preview_path("demo", "recipe_one", outputs)
    assert reused_path == preview_path
    assert len(calls) == 1


def test_web_services_adjust_clip_timing_rerenders_and_records_offsets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outputs = tmp_path / "outputs"
    project = outputs / "demo"
    clips_dir = project / "clips"
    subtitles_dir = project / "episode_subtitles" / "ep01"
    meta_dir = project / "preprocess" / "normalized"
    clips_dir.mkdir(parents=True)
    subtitles_dir.mkdir(parents=True)
    meta_dir.mkdir(parents=True)
    clip_path = clips_dir / "recipe_one.mp4"
    clip_path.write_bytes(b"old")
    (project / "render_manifest.json").write_text(
        json.dumps(
            [
                {
                    "recipe_id": "recipe_one",
                    "output_path": str(clip_path),
                    "duration_ms": 2000,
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
                "quality": {"min_clip_duration_sec": 2},
                "recipes": [
                    {
                        "id": "recipe_one",
                        "hook_id": "hook_one",
                        "breakpoint_id": "bp_one",
                        "method": "straight",
                        "segments": [{"episode": 1, "start_ms": 1000, "end_ms": 3000}],
                        "total_duration_ms": 2000,
                        "duration_tier": "S",
                        "priority_score": 18.5,
                        "coherence_score": 7,
                        "review_status": "needs_review",
                        "review_reasons": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (subtitles_dir / "ep01.json").write_text(
        json.dumps(
            {
                "episode": 1,
                "subtitle_missing": False,
                "subtitle_source": "asr_ocr_merged",
                "lines": [{"index": 1, "start_ms": 1000, "end_ms": 3000, "text": "hello"}],
            }
        ),
        encoding="utf-8",
    )
    (meta_dir / "video_meta.json").write_text(
        json.dumps(
            [
                {
                    "episode": 1,
                    "path": str(tmp_path / "source.mp4"),
                    "duration_ms": 10_000,
                    "width": 720,
                    "height": 1280,
                    "fps": 30,
                    "aspect": "9:16",
                }
            ]
        ),
        encoding="utf-8",
    )
    calls: list[dict[str, object]] = []

    def fake_render_recipe(**kwargs):
        recipe = kwargs["recipe"]
        settings = kwargs["settings"]
        call_index = len(calls)
        calls.append(kwargs)
        if call_index == 0:
            assert recipe.segments[0].start_ms == 500
            assert recipe.segments[0].end_ms == 3500
            assert recipe.total_duration_ms == 3000
        else:
            assert recipe.segments[0].start_ms == 1000
            assert recipe.segments[0].end_ms == 3000
            assert recipe.total_duration_ms == 2000
        assert settings.burn_subtitles is False
        clip_path.write_bytes(b"new")
        return {
            "recipe_id": recipe.id,
            "output_path": str(clip_path),
            "base_video_path": str(project / "work" / "recipe_one_base.mp4"),
            "srt_path": str(project / "subtitles" / "recipe_one.srt"),
            "ass_path": str(project / "subtitles" / "recipe_one.ass"),
            "duration_ms": recipe.total_duration_ms,
            "width": 720,
            "height": 1280,
            "subtitle_count": 1,
            "segment_count": 1,
            "status": "rendered",
            "command_count": 2,
            "warnings": [],
        }

    monkeypatch.setattr("web.backend.services.render_recipe", fake_render_recipe)

    result = adjust_clip_timing(
        project_id="demo",
        clip_id="recipe_one",
        start_delta_ms=-500,
        end_delta_ms=500,
        note="trim",
        outputs_root=outputs,
    )

    assert calls
    assert result["adjustment"]["start_offset_ms"] == -500
    assert result["adjustment"]["end_offset_ms"] == 500
    records = json.loads((project / "render_manifest.json").read_text(encoding="utf-8"))
    assert records[0]["duration_ms"] == 3000
    decisions = json.loads((project / "review_decisions.json").read_text(encoding="utf-8"))
    assert decisions["items"]["recipe_one"]["adjustment"]["adjusted_duration_ms"] == 3000
    assert get_project_review("demo", outputs)["items"][0]["decision"]["note"] == "trim"

    set_clip_review(project_id="demo", clip_id="recipe_one", status="approved", outputs_root=outputs)
    decisions = json.loads((project / "review_decisions.json").read_text(encoding="utf-8"))
    assert decisions["items"]["recipe_one"]["status"] == "approved"
    assert decisions["items"]["recipe_one"]["adjustment"]["start_offset_ms"] == -500

    with pytest.raises(ValueError, match="configured minimum"):
        adjust_clip_timing(
            project_id="demo",
            clip_id="recipe_one",
            start_delta_ms=1500,
            end_delta_ms=-500,
            note="too short",
            outputs_root=outputs,
        )

    reset = adjust_clip_timing(
        project_id="demo",
        clip_id="recipe_one",
        start_delta_ms=500,
        end_delta_ms=-500,
        note="reset",
        outputs_root=outputs,
    )

    assert len(calls) == 2
    assert reset["adjustment"]["start_offset_ms"] == 0
    assert reset["adjustment"]["end_offset_ms"] == 0
    assert reset["adjustment"]["adjusted_duration_ms"] == 2000
