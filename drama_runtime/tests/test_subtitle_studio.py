from __future__ import annotations

import json
from pathlib import Path

import pytest

from slicer.models import SubtitleLine
from slicer.subtitle_gen.srt_utils import parse_srt, write_srt
from web.backend.subtitle_studio import (
    _write_ass,
    get_review,
    get_subtitle_workspace,
    resolve_artifact,
    run_correction_job,
    save_manual_cues,
    save_reference,
)


def _project(tmp_path: Path) -> tuple[str, Path, Path]:
    project_id = "demo"
    outputs = tmp_path / "outputs"
    inputs = tmp_path / "data" / "input"
    (outputs / project_id).mkdir(parents=True)
    (inputs / project_id).mkdir(parents=True)
    (inputs / project_id / "ep01.mp4").write_bytes(b"video")
    return project_id, outputs, inputs


def _raw_srt(outputs: Path, project_id: str) -> Path:
    path = outputs / project_id / "subtitle_studio" / "ep01" / "asr_raw.srt"
    write_srt(
        [
            SubtitleLine(index=1, start_ms=123, end_ms=1456, text="会议记要"),
            SubtitleLine(index=2, start_ms=2000, end_ms=3100, text="不要改时间"),
        ],
        path,
    )
    return path


def test_workspace_discovers_episodes_and_existing_artifacts(tmp_path: Path) -> None:
    project_id, outputs, inputs = _project(tmp_path)
    raw = _raw_srt(outputs, project_id)

    payload = get_subtitle_workspace(project_id, input_root=inputs, outputs_root=outputs)

    assert payload["episodes"][0]["episode"] == 1
    assert payload["episodes"][0]["video_name"] == "ep01.mp4"
    assert payload["episodes"][0]["artifacts"][0]["path"] == str(raw)
    assert "burn_ready" in payload["tools"]


def test_manual_edit_preserves_asr_timestamps_and_records_diff(tmp_path: Path) -> None:
    project_id, outputs, _inputs = _project(tmp_path)
    raw = _raw_srt(outputs, project_id)

    review = save_manual_cues(
        project_id,
        1,
        [{"index": 1, "text": "会议纪要"}, {"index": 2, "text": "不要改时间"}],
        outputs_root=outputs,
    )

    corrected = parse_srt(raw.parent / "subtitle_corrected.srt")
    original = parse_srt(raw)
    assert [(line.start_ms, line.end_ms) for line in corrected] == [(line.start_ms, line.end_ms) for line in original]
    assert corrected[0].text == "会议纪要"
    assert review["changed_count"] == 1
    assert review["cues"][0]["asr_text"] == "会议记要"
    assert review["cues"][0]["reason"] == "人工编辑"
    assert "会议记要=>会议纪要" in (raw.parent / "corrections.txt").read_text(encoding="utf-8")


def test_reference_and_no_llm_correction_aligns_reference_locally(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project_id, outputs, _inputs = _project(tmp_path)
    raw = _raw_srt(outputs, project_id)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    saved = save_reference(project_id, 1, '画外音："会议纪要"\n角色："不要改时间"', outputs_root=outputs)
    run_correction_job(project_id=project_id, episode=1, outputs_root=outputs)

    assert saved["length"] > 4
    corrected = parse_srt(raw.parent / "subtitle_corrected.srt")
    assert corrected[0].text == "会议纪要"
    assert [(line.start_ms, line.end_ms) for line in corrected] == [(123, 1456), (2000, 3100)]
    assert get_review(project_id, 1, outputs_root=outputs)["changed_count"] == 1
    status = json.loads((raw.parent / "status.json").read_text(encoding="utf-8"))
    assert status["status"] == "completed"
    assert "本地对齐" in status["message"]


def test_long_storyboard_reference_extracts_and_aligns_quoted_dialogue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project_id, outputs, _inputs = _project(tmp_path)
    path = outputs / project_id / "subtitle_studio" / "ep01" / "asr_raw.srt"
    raw = [
        SubtitleLine(index=1, start_ms=0, end_ms=2120, text="Neither of them even flinched."),
        SubtitleLine(index=2, start_ms=2120, end_ms=5280, text="Chloe just smirked, taking her sweet-time button in her shirt."),
        SubtitleLine(index=3, start_ms=5280, end_ms=8180, text="Damien straightened his tie with ice in his gray eyes."),
        SubtitleLine(index=4, start_ms=8180, end_ms=9600, text="Look at you."),
        SubtitleLine(index=5, start_ms=9600, end_ms=10600, text="Right on cue."),
        SubtitleLine(index=6, start_ms=10600, end_ms=12380, text="In your own office?"),
        SubtitleLine(index=7, start_ms=12380, end_ms=15080, text="Stepped inside, nails digging bloody crestles into my palms."),
    ]
    write_srt(raw, path)
    reference = """
    画面30【画外独白】"Neither of 'em even flinched."
    画面31【画外独白】"Chloe just smirked, takin' her sweet time buttonin' her shirt."
    画面32【画外独白】"Damian straightened his tie with ice in his gray eyes."
    Damian："Look at you,"
    Damian："Right on cue."
    Elena："In your own office?"
    画面36【画外独白】"Stepped inside, nails diggin' bloody crescents into my palms."
    """
    save_reference(project_id, 1, reference, outputs_root=outputs)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    run_correction_job(project_id=project_id, episode=1, outputs_root=outputs)

    corrected = parse_srt(path.parent / "subtitle_corrected.srt")
    assert [line.text for line in corrected] == [
        "Neither of 'em even flinched.",
        "Chloe just smirked, takin' her sweet time buttonin' her shirt.",
        "Damian straightened his tie with ice in his gray eyes.",
        "Look at you,",
        "Right on cue.",
        "In your own office?",
        "Stepped inside, nails diggin' bloody crescents into my palms.",
    ]
    assert [(line.start_ms, line.end_ms) for line in corrected] == [(line.start_ms, line.end_ms) for line in raw]


def test_artifact_resolver_rejects_unknown_names(tmp_path: Path) -> None:
    project_id, outputs, _inputs = _project(tmp_path)
    _raw_srt(outputs, project_id)
    assert resolve_artifact(project_id, 1, "asr_raw.srt", outputs_root=outputs).name == "asr_raw.srt"
    with pytest.raises(FileNotFoundError):
        resolve_artifact(project_id, 1, "../../state.json", outputs_root=outputs)


def test_ass_writer_wraps_long_english_cue_to_video_width(tmp_path: Path) -> None:
    ass = tmp_path / "subtitle.ass"
    _write_ass(
        [SubtitleLine(index=1, start_ms=0, end_ms=2500, text="Stepped inside, nails diggin' bloody crescents into my palms.")],
        ass,
        width=720,
        height=1280,
        style={"font": "Hiragino Sans GB", "font_size": 48, "style": "box", "margin_v": 120},
    )

    event = next(line for line in ass.read_text(encoding="utf-8-sig").splitlines() if line.startswith("Dialogue:"))
    assert event.count(r"\N") >= 2
