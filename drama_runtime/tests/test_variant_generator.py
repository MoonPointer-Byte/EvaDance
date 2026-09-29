import json
from collections import Counter
from pathlib import Path

from slicer.models import (
    BreakpointCandidate,
    ClipRecipe,
    ClipSegment,
    CoherenceCheck,
    HookCandidate,
    PosterFrameSegment,
    VideoMeta,
)
from slicer.variant_generator import VariantSettings, _dedupe_recipes, run_variant_stage


def _hook(episode: int, time_ms: int = 1000, *, visual: bool = False, star: int = 4) -> HookCandidate:
    return HookCandidate(
        id=f"hook_ep{episode:02d}_{time_ms}",
        episode=episode,
        time_ms=time_ms,
        pattern="visual" if visual else "emotion",
        matched_keywords=["die"],
        hook_text="A strong hook.",
        followup_text="",
        followup_tension="unknown",
        star=star,
        needs_visual_confirm=visual,
        risk_flags=["needs_visual_confirm"] if visual else [],
    )


def _breakpoint(episode: int, time_ms: int, *, star: int = 4) -> BreakpointCandidate:
    return BreakpointCandidate(
        id=f"bp_ep{episode:02d}_{time_ms}",
        episode=episode,
        time_ms=time_ms,
        pattern="sudden_action",
        matched_keywords=["die"],
        breakpoint_text="A sharp breakpoint.",
        star=star,
        risk_flags=[],
    )


def _coherence(hook_episode: int, breakpoint_episode: int, *, score: int, factor: float) -> CoherenceCheck:
    return CoherenceCheck(
        id=f"coh_ep{hook_episode:02d}_to_ep{breakpoint_episode:02d}",
        hook_episode=hook_episode,
        breakpoint_episode=breakpoint_episode,
        episode_span=breakpoint_episode - hook_episode,
        coherence_score=score,
        coherence_factor=factor,
        method="single_episode" if hook_episode == breakpoint_episode else "heuristic",
        review_status="auto_pass" if score >= 7 else "needs_review",
        review_reasons=[] if score >= 7 else ["manual_continuity_review"],
        shared_characters=[],
        shared_keywords=[],
        evidence="",
    )


def _poster(episode: int, end_ms: int = 500) -> PosterFrameSegment:
    return PosterFrameSegment(
        episode=episode,
        start_ms=0,
        end_ms=end_ms,
        should_skip=True,
        static_duration_ms=end_ms,
        avg_static_diff=0,
        jump_diff=10,
        confidence=0.9,
        ocr_text="Title",
        title_match=True,
        sample_path=None,
        risk_flags=[],
    )


def _meta(episode: int, duration_ms: int = 60_000) -> VideoMeta:
    return VideoMeta(
        episode=episode,
        path=f"ep{episode:02d}.mp4",
        duration_ms=duration_ms,
        width=720,
        height=1280,
        fps=30,
        aspect="9:16",
    )


def _write_json(path: Path, items: list[object]) -> None:
    path.write_text(
        json.dumps([item.model_dump() for item in items], ensure_ascii=False),
        encoding="utf-8",
    )


def test_variant_stage_builds_same_episode_recipe(tmp_path: Path) -> None:
    hooks_path = tmp_path / "hooks.json"
    breakpoints_path = tmp_path / "breakpoints.json"
    coherence_path = tmp_path / "coherence.json"
    poster_path = tmp_path / "poster.json"
    meta_path = tmp_path / "meta.json"
    _write_json(hooks_path, [_hook(1, 1000)])
    _write_json(breakpoints_path, [_breakpoint(1, 50_000)])
    _write_json(coherence_path, [_coherence(1, 1, score=10, factor=1.0)])
    _write_json(poster_path, [_poster(1)])
    _write_json(meta_path, [_meta(1)])

    result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant",
        settings=VariantSettings(),
    )

    assert len(result.recipes) == 1
    recipe = result.recipes[0]
    assert recipe.duration_tier == "S"
    assert recipe.review_status == "auto_pass"
    assert recipe.segments[0].start_ms == 1000
    assert recipe.segments[0].end_ms == 50_000


def test_variant_stage_builds_cross_episode_recipe_with_poster_skip(tmp_path: Path) -> None:
    hooks_path = tmp_path / "hooks.json"
    breakpoints_path = tmp_path / "breakpoints.json"
    coherence_path = tmp_path / "coherence.json"
    poster_path = tmp_path / "poster.json"
    meta_path = tmp_path / "meta.json"
    _write_json(hooks_path, [_hook(1, 1000, visual=True)])
    _write_json(breakpoints_path, [_breakpoint(2, 50_000)])
    _write_json(coherence_path, [_coherence(1, 2, score=7, factor=0.9)])
    _write_json(poster_path, [_poster(1, 500), _poster(2, 800)])
    _write_json(meta_path, [_meta(1, 60_000), _meta(2, 60_000)])

    result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant",
        settings=VariantSettings(),
    )

    assert len(result.recipes) == 1
    recipe = result.recipes[0]
    assert recipe.duration_tier == "M"
    assert recipe.review_status == "needs_review"
    assert recipe.review_reasons == ["cross_episode", "needs_visual_confirm"]
    assert [(segment.episode, segment.start_ms, segment.end_ms) for segment in recipe.segments] == [
        (1, 1000, 60_000),
        (2, 800, 50_000),
    ]
    assert recipe.coherence_score == 7


def test_variant_stage_uses_lower_strength_as_backup_and_sorts_by_strength(tmp_path: Path) -> None:
    hooks_path = tmp_path / "hooks.json"
    breakpoints_path = tmp_path / "breakpoints.json"
    coherence_path = tmp_path / "coherence.json"
    poster_path = tmp_path / "poster.json"
    meta_path = tmp_path / "meta.json"
    _write_json(
        hooks_path,
        [
            _hook(1, 1_000, star=3),
            _hook(1, 2_000, star=5),
        ],
    )
    _write_json(
        breakpoints_path,
        [
            _breakpoint(1, 20_000, star=2),
            _breakpoint(1, 30_000, star=5),
        ],
    )
    _write_json(coherence_path, [_coherence(1, 1, score=10, factor=1.0)])
    _write_json(poster_path, [])
    _write_json(meta_path, [_meta(1, 60_000)])

    result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant",
        settings=VariantSettings(min_hook_star=1, min_breakpoint_star=1, overlap_dedupe_ratio=0),
    )

    assert len(result.recipes) == 4
    assert [(recipe.hook_star, recipe.breakpoint_star) for recipe in result.recipes] == [
        (5, 5),
        (5, 2),
        (3, 5),
        (3, 2),
    ]


def test_variant_stage_reuses_hook_quota_to_reach_target_material_count(tmp_path: Path) -> None:
    hooks_path = tmp_path / "hooks.json"
    breakpoints_path = tmp_path / "breakpoints.json"
    coherence_path = tmp_path / "coherence.json"
    poster_path = tmp_path / "poster.json"
    meta_path = tmp_path / "meta.json"
    _write_json(hooks_path, [_hook(1, 1_000, star=5)])
    _write_json(
        breakpoints_path,
        [
            _breakpoint(1, 20_000, star=5),
            _breakpoint(1, 30_000, star=4),
            _breakpoint(1, 40_000, star=3),
        ],
    )
    _write_json(coherence_path, [_coherence(1, 1, score=10, factor=1.0)])
    _write_json(poster_path, [])
    _write_json(meta_path, [_meta(1, 60_000)])

    result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant",
        settings=VariantSettings(overlap_dedupe_ratio=0),
        target_material_count=3,
        hook_usage_limits={"5": 3},
        breakpoint_usage_limit=1,
    )

    assert len(result.recipes) == 3
    assert len({(recipe.hook_id, recipe.breakpoint_id) for recipe in result.recipes}) == 3
    assert [recipe.breakpoint_star for recipe in result.recipes] == [5, 4, 3]
    generation = result.review_manifest["generation"]
    assert generation["target_material_count"] == 3
    assert generation["shortfall_count"] == 0
    assert generation["stage_counts"] == {"default_pairing": 1, "usage_reuse": 2}


def test_variant_stage_reports_shortfall_when_unique_pairs_are_exhausted(tmp_path: Path) -> None:
    hooks_path = tmp_path / "hooks.json"
    breakpoints_path = tmp_path / "breakpoints.json"
    coherence_path = tmp_path / "coherence.json"
    poster_path = tmp_path / "poster.json"
    meta_path = tmp_path / "meta.json"
    _write_json(hooks_path, [_hook(1, 1_000, star=5)])
    _write_json(breakpoints_path, [_breakpoint(1, 20_000, star=5)])
    _write_json(coherence_path, [_coherence(1, 1, score=10, factor=1.0)])
    _write_json(poster_path, [])
    _write_json(meta_path, [_meta(1, 60_000)])

    result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant",
        settings=VariantSettings(),
        target_material_count=3,
        hook_usage_limits={"5": 3},
        breakpoint_usage_limit=3,
    )

    generation = result.review_manifest["generation"]
    assert len(result.recipes) == 1
    assert generation["shortfall_count"] == 2
    assert generation["shortfall_reason"] == "no_unused_legal_combinations"


def test_variant_stage_trims_one_frame_at_cross_episode_heads_when_no_poster_detected(tmp_path: Path) -> None:
    hooks_path = tmp_path / "hooks.json"
    breakpoints_path = tmp_path / "breakpoints.json"
    coherence_path = tmp_path / "coherence.json"
    poster_path = tmp_path / "poster.json"
    meta_path = tmp_path / "meta.json"
    _write_json(hooks_path, [_hook(1, 1_000)])
    _write_json(breakpoints_path, [_breakpoint(2, 50_000)])
    _write_json(coherence_path, [_coherence(1, 2, score=7, factor=0.9)])
    _write_json(poster_path, [])
    _write_json(meta_path, [_meta(1, 60_000), _meta(2, 60_000)])

    result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant",
        settings=VariantSettings(),
    )

    assert [(segment.episode, segment.start_ms, segment.end_ms) for segment in result.recipes[0].segments] == [
        (1, 1000, 60_000),
        (2, 33, 50_000),
    ]


def test_variant_stage_filters_short_recipes_and_reports_target_shortfall(tmp_path: Path) -> None:
    hooks_path = tmp_path / "hooks.json"
    breakpoints_path = tmp_path / "breakpoints.json"
    coherence_path = tmp_path / "coherence.json"
    poster_path = tmp_path / "poster.json"
    meta_path = tmp_path / "meta.json"
    _write_json(hooks_path, [_hook(1, 1_000, star=5)])
    _write_json(
        breakpoints_path,
        [
            _breakpoint(1, 19_000, star=5),
            _breakpoint(1, 21_000, star=4),
            _breakpoint(1, 31_000, star=3),
        ],
    )
    _write_json(coherence_path, [_coherence(1, 1, score=10, factor=1.0)])
    _write_json(poster_path, [])
    _write_json(meta_path, [_meta(1, 60_000)])

    result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant",
        settings=VariantSettings(overlap_dedupe_ratio=0),
        min_clip_duration_sec=20,
        target_clip_count=3,
        hook_usage_limits={"5": 3},
        breakpoint_usage_limit=1,
    )

    assert [recipe.total_duration_ms for recipe in result.recipes] == [20_000, 30_000]
    assert result.review_manifest["counts"]["discarded"]["duration_too_short"] == 1
    assert result.review_manifest["generation"]["target_clip_count"] == 3
    assert result.review_manifest["generation"]["shortfall_count"] == 1


def test_variant_stage_target_clip_count_limits_results_and_default_keeps_short_recipe(tmp_path: Path) -> None:
    hooks_path = tmp_path / "hooks.json"
    breakpoints_path = tmp_path / "breakpoints.json"
    coherence_path = tmp_path / "coherence.json"
    poster_path = tmp_path / "poster.json"
    meta_path = tmp_path / "meta.json"
    _write_json(hooks_path, [_hook(1, 1_000, star=5)])
    _write_json(breakpoints_path, [_breakpoint(1, 4_000, star=5), _breakpoint(1, 30_000, star=4)])
    _write_json(coherence_path, [_coherence(1, 1, score=10, factor=1.0)])
    _write_json(poster_path, [])
    _write_json(meta_path, [_meta(1, 60_000)])

    default_result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant-default",
        settings=VariantSettings(overlap_dedupe_ratio=1.0),
    )
    limited_result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant-limited",
        settings=VariantSettings(),
        target_clip_count=1,
        hook_usage_limits={"5": 2},
    )

    assert any(recipe.total_duration_ms == 3_000 for recipe in default_result.recipes)
    assert len(limited_result.recipes) == 1
    assert limited_result.review_manifest["generation"]["shortfall_count"] == 0


def test_variant_stage_target_mode_applies_overlap_dedupe(tmp_path: Path) -> None:
    hooks_path = tmp_path / "hooks.json"
    breakpoints_path = tmp_path / "breakpoints.json"
    coherence_path = tmp_path / "coherence.json"
    poster_path = tmp_path / "poster.json"
    meta_path = tmp_path / "meta.json"
    _write_json(hooks_path, [_hook(1, 1_000, star=5), _hook(1, 2_000, star=4)])
    _write_json(breakpoints_path, [_breakpoint(1, 20_000, star=5), _breakpoint(1, 21_000, star=4)])
    _write_json(coherence_path, [_coherence(1, 1, score=10, factor=1.0)])
    _write_json(poster_path, [])
    _write_json(meta_path, [_meta(1, 60_000)])

    result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant-target-dedupe",
        settings=VariantSettings(overlap_dedupe_ratio=0.8),
        target_clip_count=4,
        hook_usage_limits={"5": 4, "4": 4},
        breakpoint_usage_limit=4,
    )

    assert len(result.recipes) == 1
    assert result.review_manifest["counts"]["discarded"]["overlap_dedupe"] == 3
    assert result.review_manifest["generation"]["shortfall_count"] == 3


def test_variant_stage_diversity_preserves_two_distinct_ranges(tmp_path: Path) -> None:
    hooks_path = tmp_path / "hooks.json"
    breakpoints_path = tmp_path / "breakpoints.json"
    coherence_path = tmp_path / "coherence.json"
    poster_path = tmp_path / "poster.json"
    meta_path = tmp_path / "meta.json"
    _write_json(hooks_path, [_hook(1, 1_000, star=5), _hook(1, 60_000, star=4)])
    _write_json(breakpoints_path, [_breakpoint(1, 40_000, star=4), _breakpoint(1, 100_000, star=5)])
    _write_json(coherence_path, [_coherence(1, 1, score=10, factor=1.0)])
    _write_json(poster_path, [])
    _write_json(meta_path, [_meta(1, 120_000)])

    result = run_variant_stage(
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=breakpoints_path,
        coherence_checks_path=coherence_path,
        poster_segments_path=poster_path,
        video_meta_path=meta_path,
        output_dir=tmp_path / "variant-diverse",
        settings=VariantSettings(overlap_dedupe_ratio=0.8),
        target_clip_count=3,
    )

    assert len(result.recipes) == 2
    assert {(recipe.segments[0].start_ms, recipe.segments[-1].end_ms) for recipe in result.recipes} == {
        (1_000, 40_000),
        (60_000, 100_000),
    }
    generation = result.review_manifest["generation"]
    assert generation["unique_hook_count"] == 2
    assert generation["unique_breakpoint_count"] == 2
    assert generation["selected_count"] == 2
    assert generation["shortfall"] == 1


def test_variant_stage_rejects_overlap_equal_to_threshold() -> None:
    def recipe(recipe_id: str, hook_id: str, breakpoint_id: str, start_ms: int, end_ms: int) -> ClipRecipe:
        return ClipRecipe(
            id=recipe_id,
            hook_id=hook_id,
            breakpoint_id=breakpoint_id,
            method="straight",
            segments=[ClipSegment(episode=1, start_ms=start_ms, end_ms=end_ms)],
            total_duration_ms=end_ms - start_ms,
            duration_tier="M",
            priority_score=10,
            coherence_score=10,
            review_status="auto_pass",
            review_reasons=[],
        )

    discarded: Counter[str] = Counter()
    kept = _dedupe_recipes(
        [
            recipe("left", "hook_left", "bp_left", 0, 100_000),
            recipe("right", "hook_right", "bp_right", 20_000, 120_000),
        ],
        settings=VariantSettings(overlap_dedupe_ratio=0.8),
        discarded=discarded,
    )

    assert [item.id for item in kept] == ["left"]
    assert discarded["overlap_dedupe"] == 1
