import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from slicer.models import EpisodeSubtitle, SubtitleLine
from slicer.subtitle_alignment import SRTAlignmentReport
from slicer.subtitle_gen.settings import SubtitleGenSettings
from slicer.subtitle_gen.srt_utils import write_srt
from web.backend.tasks import _materialize_uploaded_subtitles, _run_subtitle_stage


def _write_uploaded_srt(path: Path) -> None:
    write_srt(
        [
            SubtitleLine(index=1, start_ms=0, end_ms=1000, text="Where is my father?"),
            SubtitleLine(index=2, start_ms=1500, end_ms=2500, text="I will protect you."),
        ],
        path,
    )


def _report(status: str) -> SRTAlignmentReport:
    return SRTAlignmentReport(
        episode=1,
        status=status,
        line_count=2,
        sampled_count=3,
        readable_ocr_count=3,
        avg_similarity=0.12 if status == "fail" else 0.91,
        pass_ratio=0.0 if status == "fail" else 1.0,
        low_similarity_count=3 if status == "fail" else 0,
        notes=["subtitle_offset_warning: mismatch"] if status == "fail" else ["ok"],
        samples=[],
    )


def test_materialize_uploaded_srt_keeps_failed_alignment_when_regeneration_disabled(
    tmp_path: Path,
    monkeypatch,
) -> None:
    input_srt = tmp_path / "input" / "ep01.srt"
    input_srt.parent.mkdir()
    _write_uploaded_srt(input_srt)
    video_dir = tmp_path / "videos"
    video_dir.mkdir()
    (video_dir / "ep01.mp4").write_text("video", encoding="utf-8")
    monkeypatch.setattr("web.backend.tasks.validate_srt_ocr_alignment", lambda **kwargs: _report("fail"))

    result = _materialize_uploaded_subtitles(
        [(1, input_srt)],
        tmp_path / "subtitles",
        video_dir=video_dir,
        work_dir=tmp_path / "work",
        settings=SubtitleGenSettings(regenerate_on_misalign=False),
    )

    assert result.count == 1
    assert result.misaligned_count == 1
    payload = json.loads((tmp_path / "subtitles" / "ep01" / "ep01.json").read_text(encoding="utf-8"))
    assert payload["subtitle_source"] == "original"
    assert json.loads((tmp_path / "subtitles" / "ep01" / "ep01_srt_alignment.json").read_text(encoding="utf-8"))[
        "status"
    ] == "fail"
    summary = (tmp_path / "subtitles" / "summary_report.md").read_text(encoding="utf-8")
    assert "需人工复核" in summary


def test_materialize_uploaded_srt_regenerates_failed_alignment_when_enabled(
    tmp_path: Path,
    monkeypatch,
) -> None:
    input_srt = tmp_path / "input" / "ep01.srt"
    input_srt.parent.mkdir()
    _write_uploaded_srt(input_srt)
    video_dir = tmp_path / "videos"
    video_dir.mkdir()
    (video_dir / "ep01.mp4").write_text("video", encoding="utf-8")
    monkeypatch.setattr("web.backend.tasks.validate_srt_ocr_alignment", lambda **kwargs: _report("fail"))

    class FakePipeline:
        def __init__(self, *, settings, work_root, output_root, llm_client=None, require_ocr=False) -> None:
            self.output_root = output_root

        def process_video(self, *, episode: int, video_path: Path, pause_check=None):
            ep_name = f"ep{episode:02d}"
            output_dir = self.output_root / ep_name
            output_dir.mkdir(parents=True, exist_ok=True)
            srt_path = output_dir / f"{ep_name}.srt"
            json_path = output_dir / f"{ep_name}.json"
            line = SubtitleLine(index=1, start_ms=0, end_ms=1000, text="Regenerated subtitle")
            write_srt([line], srt_path)
            json_path.write_text(
                EpisodeSubtitle(
                    episode=episode,
                    lines=[line],
                    subtitle_missing=False,
                    subtitle_source="asr_ocr_merged",
                ).model_dump_json(),
                encoding="utf-8",
            )
            return SimpleNamespace(final_srt_path=srt_path, final_json_path=json_path)

    monkeypatch.setattr("web.backend.tasks.SubtitlePipeline", FakePipeline)

    result = _materialize_uploaded_subtitles(
        [(1, input_srt)],
        tmp_path / "subtitles",
        video_dir=video_dir,
        work_dir=tmp_path / "work",
        settings=SubtitleGenSettings(regenerate_on_misalign=True),
    )

    assert result.count == 1
    assert result.regenerated == 1
    payload = json.loads((tmp_path / "subtitles" / "ep01" / "ep01.json").read_text(encoding="utf-8"))
    assert payload["subtitle_source"] == "asr_ocr_merged"
    assert "Regenerated subtitle" in (tmp_path / "subtitles" / "ep01" / "ep01.srt").read_text(encoding="utf-8")
    assert "已重生成" in (tmp_path / "subtitles" / "summary_report.md").read_text(encoding="utf-8")


def test_run_subtitle_stage_skips_existing_complete_episode(tmp_path: Path, monkeypatch) -> None:
    input_dir = tmp_path / "input"
    video_dir = tmp_path / "videos"
    subtitle_dir = tmp_path / "episode_subtitles"
    work_dir = tmp_path / "work"
    state_path = tmp_path / "state.json"
    input_dir.mkdir()
    video_dir.mkdir()
    for episode in (1, 2):
        (video_dir / f"ep{episode:02d}.mp4").write_text("video", encoding="utf-8")
    existing_dir = subtitle_dir / "ep01"
    existing_dir.mkdir(parents=True)
    (existing_dir / "ep01.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nExisting\n", encoding="utf-8")
    (existing_dir / "ep01.json").write_text(
        EpisodeSubtitle(
            episode=1,
            lines=[SubtitleLine(index=1, start_ms=0, end_ms=1000, text="Existing")],
            subtitle_missing=False,
            subtitle_source="asr_ocr_merged",
        ).model_dump_json(),
        encoding="utf-8",
    )
    (existing_dir / "ep01_quality.json").write_text(
        json.dumps(
            {
                "status": "pass",
                "line_count": 1,
                "ocr_text_count": 1,
                "sampled_ocr_count": 1,
                "avg_asr_ocr_similarity": 0.95,
            }
        ),
        encoding="utf-8",
    )
    processed: list[int] = []

    class FakePipeline:
        def __init__(self, *, settings, work_root, output_root, llm_client=None, require_ocr=False) -> None:
            self.output_root = output_root

        def process_video(self, *, episode: int, video_path: Path, pause_check=None):
            processed.append(episode)
            ep_name = f"ep{episode:02d}"
            output_dir = self.output_root / ep_name
            output_dir.mkdir(parents=True, exist_ok=True)
            srt_path = output_dir / f"{ep_name}.srt"
            json_path = output_dir / f"{ep_name}.json"
            line = SubtitleLine(index=1, start_ms=0, end_ms=1000, text="Generated subtitle")
            write_srt([line], srt_path)
            json_path.write_text(
                EpisodeSubtitle(
                    episode=episode,
                    lines=[line],
                    subtitle_missing=False,
                    subtitle_source="asr_ocr_merged",
                ).model_dump_json(),
                encoding="utf-8",
            )
            (output_dir / f"{ep_name}_quality.json").write_text(
                json.dumps({"status": "pass", "line_count": 1, "ocr_text_count": 1, "sampled_ocr_count": 1}),
                encoding="utf-8",
            )
            return SimpleNamespace(
                episode=episode,
                final_srt_path=srt_path,
                quality=SimpleNamespace(
                    status="pass",
                    line_count=1,
                    ocr_text_count=1,
                    sampled_ocr_count=1,
                    avg_asr_ocr_similarity=0.9,
                    notes=[],
                ),
                asr_engine_used="fake",
            )

    monkeypatch.setattr("web.backend.tasks.SubtitlePipeline", FakePipeline)
    monkeypatch.setattr("web.backend.tasks.load_subtitle_settings", lambda path: SubtitleGenSettings(use_llm_merge=False))

    _run_subtitle_stage(
        project_id="demo",
        input_dir=input_dir,
        video_dir=video_dir,
        subtitle_dir=subtitle_dir,
        work_dir=work_dir,
        state_path=state_path,
        config_path=tmp_path / "missing.yaml",
        force=False,
    )

    assert processed == [2]
    assert (subtitle_dir / "ep01" / "ep01.srt").read_text(encoding="utf-8").startswith("1\n")
    assert (subtitle_dir / "ep02" / "ep02.srt").exists()
    summary = (subtitle_dir / "summary_report.md").read_text(encoding="utf-8")
    assert "| 01 | pass |" in summary
    assert "| 02 | pass |" in summary
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["stages"]["subtitle"]["metrics"]["generated"] == 1
    assert state["stages"]["subtitle"]["metrics"]["skipped"] == 1


def _run_subtitle_matrix(
    tmp_path: Path,
    monkeypatch,
    *,
    uploaded_episodes: set[int],
    fail_episode: int | None = None,
) -> tuple[list[int], Path, dict]:
    input_dir = tmp_path / "input"
    video_dir = tmp_path / "videos"
    subtitle_dir = tmp_path / "episode_subtitles"
    work_dir = tmp_path / "work"
    state_path = tmp_path / "state.json"
    input_dir.mkdir()
    video_dir.mkdir()
    for episode in range(1, 5):
        (video_dir / f"{episode}.mp4").write_text("video", encoding="utf-8")
        if episode in uploaded_episodes:
            write_srt(
                [SubtitleLine(index=1, start_ms=0, end_ms=1000, text=f"Uploaded {episode}")],
                input_dir / f"{episode}.srt",
            )

    def fake_alignment(**kwargs):
        return replace(_report("pass"), episode=kwargs["episode"], line_count=1)

    processed: list[int] = []

    class FakePipeline:
        def __init__(self, *, settings, work_root, output_root, llm_client=None, require_ocr=False) -> None:
            self.output_root = output_root

        def process_video(self, *, episode: int, video_path: Path, pause_check=None):
            processed.append(episode)
            if episode == fail_episode:
                raise RuntimeError(f"generation failed for episode {episode}")
            ep_name = f"ep{episode:02d}"
            output_dir = self.output_root / ep_name
            output_dir.mkdir(parents=True, exist_ok=True)
            srt_path = output_dir / f"{ep_name}.srt"
            json_path = output_dir / f"{ep_name}.json"
            line = SubtitleLine(index=1, start_ms=0, end_ms=1000, text=f"Generated {episode}")
            write_srt([line], srt_path)
            json_path.write_text(
                EpisodeSubtitle(
                    episode=episode,
                    lines=[line],
                    subtitle_missing=False,
                    subtitle_source="asr_ocr_merged",
                ).model_dump_json(),
                encoding="utf-8",
            )
            quality = SimpleNamespace(
                status="pass",
                line_count=1,
                ocr_text_count=1,
                sampled_ocr_count=1,
                avg_asr_ocr_similarity=0.9,
                notes=[],
            )
            return SimpleNamespace(
                episode=episode,
                final_srt_path=srt_path,
                final_json_path=json_path,
                quality=quality,
                asr_engine_used="fake",
            )

    monkeypatch.setattr("web.backend.tasks.validate_srt_ocr_alignment", fake_alignment)
    monkeypatch.setattr("web.backend.tasks.SubtitlePipeline", FakePipeline)
    monkeypatch.setattr("web.backend.tasks.load_subtitle_settings", lambda path: SubtitleGenSettings(use_llm_merge=False))

    _run_subtitle_stage(
        project_id="demo",
        input_dir=input_dir,
        video_dir=video_dir,
        subtitle_dir=subtitle_dir,
        work_dir=work_dir,
        state_path=state_path,
        config_path=tmp_path / "missing.yaml",
    )
    return processed, subtitle_dir, json.loads(state_path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("uploaded_episodes", "expected_generated"),
    [
        pytest.param({1, 2, 3, 4}, [], id="all-uploaded"),
        pytest.param(set(), [1, 2, 3, 4], id="none-uploaded"),
        pytest.param({1, 2}, [3, 4], id="partially-uploaded"),
    ],
)
def test_subtitle_stage_preserves_uploads_and_generates_only_missing_episodes(
    tmp_path: Path,
    monkeypatch,
    uploaded_episodes: set[int],
    expected_generated: list[int],
) -> None:
    processed, subtitle_dir, state = _run_subtitle_matrix(
        tmp_path,
        monkeypatch,
        uploaded_episodes=uploaded_episodes,
    )

    assert processed == expected_generated
    for episode in range(1, 5):
        ep_name = f"ep{episode:02d}"
        payload = EpisodeSubtitle.model_validate_json(
            (subtitle_dir / ep_name / f"{ep_name}.json").read_text(encoding="utf-8")
        )
        assert (subtitle_dir / ep_name / f"{ep_name}.srt").exists()
        expected_source = "original" if episode in uploaded_episodes else "asr_ocr_merged"
        assert payload.subtitle_source == expected_source
    metrics = state["stages"]["subtitle"]["metrics"]
    assert metrics["episodes"] == 4
    assert metrics["uploaded"] == len(uploaded_episodes)
    assert metrics["generated"] == len(expected_generated)
    assert state["status"] == "completed"


def test_subtitle_generation_failure_marks_overall_failed(tmp_path: Path, monkeypatch) -> None:
    with pytest.raises(RuntimeError, match="generation failed for episode 3"):
        _run_subtitle_matrix(tmp_path, monkeypatch, uploaded_episodes=set(), fail_episode=3)

    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "failed"
    assert state["stages"]["subtitle"]["status"] == "failed"
