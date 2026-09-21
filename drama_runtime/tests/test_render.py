import json
from pathlib import Path

from slicer.models import ClipRecipe, ClipSegment, EpisodeSubtitle, SubtitleLine
from slicer.render import (
    RenderSettings,
    RenderedClipRecord,
    _segment_command,
    build_clip_subtitles,
    load_render_settings,
    run_render_stage,
    write_ass,
)


def test_build_clip_subtitles_retimes_across_segments() -> None:
    recipe = ClipRecipe(
        id="recipe_1",
        hook_id="hook_1",
        breakpoint_id="bp_1",
        method="straight",
        segments=[
            ClipSegment(episode=1, start_ms=1000, end_ms=5000),
            ClipSegment(episode=2, start_ms=500, end_ms=4500),
        ],
        total_duration_ms=8000,
        duration_tier="S",
        priority_score=10,
        coherence_score=7,
        review_status="needs_review",
        review_reasons=["cross_episode"],
    )
    subtitles = {
        1: EpisodeSubtitle(
            episode=1,
            subtitle_missing=False,
            subtitle_source="asr_ocr_merged",
            lines=[
                SubtitleLine(index=1, start_ms=0, end_ms=900, text="before"),
                SubtitleLine(index=2, start_ms=1200, end_ms=2200, text="first"),
                SubtitleLine(index=3, start_ms=4800, end_ms=5400, text="clipped"),
            ],
        ),
        2: EpisodeSubtitle(
            episode=2,
            subtitle_missing=False,
            subtitle_source="asr_ocr_merged",
            lines=[
                SubtitleLine(index=1, start_ms=800, end_ms=1800, text="second"),
                SubtitleLine(index=2, start_ms=5000, end_ms=5600, text="after"),
            ],
        ),
    }

    lines = build_clip_subtitles(recipe=recipe, subtitles=subtitles)

    assert [(line.start_ms, line.end_ms, line.text) for line in lines] == [
        (200, 1200, "first"),
        (3800, 4000, "clipped"),
        (4300, 5300, "second"),
    ]


def test_write_ass_uses_fixed_resolution_and_wraps_text(tmp_path: Path) -> None:
    ass_path = tmp_path / "clip.ass"
    write_ass(
        lines=[
            SubtitleLine(
                index=1,
                start_ms=0,
                end_ms=2000,
                text="This is a deliberately long subtitle line that should wrap",
            )
        ],
        path=ass_path,
        width=720,
        height=1280,
        settings=RenderSettings(
            subtitle_font="Hiragino Sans GB",
            subtitle_font_size=42,
            max_subtitle_chars_per_line=24,
        ),
    )

    text = ass_path.read_text(encoding="utf-8")
    assert "PlayResX: 720" in text
    assert "PlayResY: 1280" in text
    assert "Style: Default,Hiragino Sans GB,42" in text
    assert r"\N" in text


def test_load_render_settings_applies_selected_preset(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.yaml"
    settings_path.write_text(
        """
render:
  crf: 23
  target_width: 720
  target_height: 1280
render_presets:
  selected: hd
  profiles:
    hd:
      label: HD
      target_width: 1080
      target_height: 1920
      fit_mode: contain
      target_fps: 30
      crf: 19
      preset: slow
      audio_bitrate: 192k
""",
        encoding="utf-8",
    )

    settings = load_render_settings(settings_path)

    assert settings.output_preset == "hd"
    assert settings.target_width == 1080
    assert settings.target_height == 1920
    assert settings.fit_mode == "contain"
    assert settings.crf == 19
    assert settings.preset == "slow"


def test_segment_command_uses_target_resolution_and_bitrate(tmp_path: Path) -> None:
    command = _segment_command(
        source_path=tmp_path / "source.mp4",
        segment=ClipSegment(episode=1, start_ms=1000, end_ms=4000),
        output_path=tmp_path / "segment.mp4",
        settings=RenderSettings(
            target_width=540,
            target_height=960,
            fit_mode="cover",
            video_bitrate="1500k",
            maxrate="1800k",
            bufsize="3000k",
        ),
    )

    joined = " ".join(command)
    assert command.index("-ss") < command.index("-i")
    assert "fps=30,scale=540:960:force_original_aspect_ratio=increase,crop=540:960,setsar=1" in joined
    assert "-b:v 1500k" in joined
    assert "-maxrate 1800k" in joined
    assert "-bufsize 3000k" in joined
    assert "-crf" not in command


def test_segment_command_can_letterbox_horizontal_video(tmp_path: Path) -> None:
    command = _segment_command(
        source_path=tmp_path / "source.mp4",
        segment=ClipSegment(episode=1, start_ms=1000, end_ms=4000),
        output_path=tmp_path / "segment.mp4",
        settings=RenderSettings(target_width=720, target_height=1280, fit_mode="contain"),
    )

    joined = " ".join(command)
    assert "scale=720:1280:force_original_aspect_ratio=decrease" in joined
    assert "pad=720:1280:(ow-iw)/2:(oh-ih)/2:color=black" in joined
    assert "crop=720:1280" not in joined


def _render_recipe(recipe_id: str, duration_ms: int) -> ClipRecipe:
    return ClipRecipe(
        id=recipe_id,
        hook_id=f"hook_{recipe_id}",
        breakpoint_id=f"bp_{recipe_id}",
        method="straight",
        segments=[ClipSegment(episode=1, start_ms=0, end_ms=duration_ms)],
        total_duration_ms=duration_ms,
        duration_tier="S",
        priority_score=10,
        coherence_score=10,
        review_status="auto_pass",
        review_reasons=[],
    )


def test_render_stage_prefilters_and_rejects_short_actual_outputs(
    tmp_path: Path,
    monkeypatch,
) -> None:
    recipes = [
        _render_recipe("planned_short", 10_000),
        _render_recipe("actual_short", 25_000),
        _render_recipe("valid", 30_000),
    ]
    recipes_path = tmp_path / "recipes.json"
    meta_path = tmp_path / "meta.json"
    recipes_path.write_text(json.dumps([item.model_dump() for item in recipes]), encoding="utf-8")
    meta_path.write_text("[]", encoding="utf-8")
    calls: list[str] = []

    def fake_render_recipe(**kwargs):
        recipe = kwargs["recipe"]
        calls.append(recipe.id)
        actual_duration = 19_000 if recipe.id == "actual_short" else 22_000
        return RenderedClipRecord(
            recipe_id=recipe.id,
            output_path=str(tmp_path / f"{recipe.id}.mp4"),
            base_video_path=str(tmp_path / f"{recipe.id}-base.mp4"),
            srt_path=str(tmp_path / f"{recipe.id}.srt"),
            ass_path=str(tmp_path / f"{recipe.id}.ass"),
            duration_ms=actual_duration,
            width=720,
            height=1280,
            subtitle_count=0,
            segment_count=1,
            status="rendered",
            command_count=1,
            warnings=[],
        )

    monkeypatch.setattr("slicer.render.render_recipe", fake_render_recipe)
    result = run_render_stage(
        clip_recipes_path=recipes_path,
        subtitle_dir=tmp_path / "subtitles",
        video_meta_path=meta_path,
        output_dir=tmp_path / "render",
        settings=RenderSettings(),
        min_clip_duration_sec=20,
        target_clip_count=2,
    )

    assert calls == ["actual_short", "valid"]
    assert [item.recipe_id for item in result.rendered] == ["valid"]
    assert result.rejected_short_recipe_ids == ["planned_short", "actual_short"]
    assert result.shortfall_count == 1
    manifest = json.loads((tmp_path / "render" / "render_manifest.json").read_text(encoding="utf-8"))
    assert [item["recipe_id"] for item in manifest] == ["valid"]


def test_render_stage_default_duration_and_count_keep_existing_behavior(tmp_path: Path, monkeypatch) -> None:
    recipes = [_render_recipe("one", 1_000), _render_recipe("two", 2_000)]
    recipes_path = tmp_path / "recipes.json"
    meta_path = tmp_path / "meta.json"
    recipes_path.write_text(json.dumps([item.model_dump() for item in recipes]), encoding="utf-8")
    meta_path.write_text("[]", encoding="utf-8")

    def fake_render_recipe(**kwargs):
        recipe = kwargs["recipe"]
        return RenderedClipRecord(
            recipe_id=recipe.id,
            output_path=str(tmp_path / f"{recipe.id}.mp4"),
            base_video_path=str(tmp_path / f"{recipe.id}-base.mp4"),
            srt_path=str(tmp_path / f"{recipe.id}.srt"),
            ass_path=str(tmp_path / f"{recipe.id}.ass"),
            duration_ms=recipe.total_duration_ms,
            width=720,
            height=1280,
            subtitle_count=0,
            segment_count=1,
            status="rendered",
            command_count=1,
            warnings=[],
        )

    monkeypatch.setattr("slicer.render.render_recipe", fake_render_recipe)
    result = run_render_stage(
        clip_recipes_path=recipes_path,
        subtitle_dir=tmp_path / "subtitles",
        video_meta_path=meta_path,
        output_dir=tmp_path / "render",
        settings=RenderSettings(),
    )

    assert [item.recipe_id for item in result.rendered] == ["one", "two"]
    assert result.shortfall_count == 0
    assert result.rejected_short_recipe_ids == []
