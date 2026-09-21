from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml
from pydantic import BaseModel, ConfigDict, Field

from slicer.models import (
    BreakpointCandidate,
    ClipRecipe,
    ClipSegment,
    CoherenceCheck,
    HookCandidate,
    PosterFrameSegment,
    VideoMeta,
)


class VariantSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    min_hook_star: int = Field(default=1, ge=1, le=5)
    min_breakpoint_star: int = Field(default=1, ge=1, le=5)
    hook_usage_limits: dict[str, int] = Field(
        default_factory=lambda: {"5": 1, "4": 1, "3": 1, "2": 1, "1": 1}
    )
    breakpoint_usage_limit: int = Field(default=1, ge=1)
    max_hooks_per_episode: int = Field(default=5, ge=1)
    max_breakpoints_per_episode: int = Field(default=5, ge=1)
    max_variants_per_episode: int = Field(default=15, ge=1)
    max_total_variants: int = Field(default=200, ge=1)
    review_queue_limit: int = Field(default=50, ge=1)
    max_episode_span: int = Field(default=5, ge=0)
    min_duration_ms: int = Field(default=0, ge=0)
    min_clip_duration_sec: float = Field(default=0, ge=0)
    target_clip_count: int | None = Field(default=None, ge=1)
    max_duration_ms: int = Field(default=24 * 60 * 60 * 1000, ge=1)
    overlap_dedupe_ratio: float = Field(default=0.8, ge=0, le=1)
    same_pair_duration_slop_ms: int = Field(default=10_000, ge=0)
    fixed_head_trim_frames: int = Field(default=1, ge=0)


@dataclass
class VariantStageResult:
    recipes: list[ClipRecipe]
    review_manifest: dict[str, Any]
    output_dir: Path


def load_variant_settings(path: Path = Path("config/settings.yaml")) -> VariantSettings:
    if not path.exists():
        return VariantSettings()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return VariantSettings(**(data.get("variant") or {}))


def run_variant_stage(
    *,
    hook_candidates_path: Path,
    breakpoint_candidates_path: Path,
    coherence_checks_path: Path,
    poster_segments_path: Path,
    video_meta_path: Path,
    output_dir: Path,
    settings: VariantSettings,
    target_material_count: int | None = None,
    target_clip_count: int | None = None,
    min_clip_duration_sec: float | None = None,
    hook_usage_limits: dict[str, int] | None = None,
    breakpoint_usage_limit: int | None = None,
    pause_check: Callable[[], None] | None = None,
) -> VariantStageResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    effective_target_count = (
        target_clip_count
        if target_clip_count is not None
        else target_material_count
        if target_material_count is not None
        else settings.target_clip_count
    )
    if min_clip_duration_sec is not None:
        settings = settings.model_copy(update={"min_clip_duration_sec": min_clip_duration_sec})
    if pause_check:
        pause_check()
    hooks = _limit_per_episode(
        [item for item in _load_hooks(hook_candidates_path) if item.star >= settings.min_hook_star],
        limit=settings.max_hooks_per_episode,
    )
    breakpoints = _limit_per_episode(
        [item for item in _load_breakpoints(breakpoint_candidates_path) if item.star >= settings.min_breakpoint_star],
        limit=settings.max_breakpoints_per_episode,
    )
    coherence_by_pair = {
        (item.hook_episode, item.breakpoint_episode): item for item in _load_coherence_checks(coherence_checks_path)
    }
    poster_by_episode = {item.episode: item for item in _load_poster_segments(poster_segments_path)}
    meta_by_episode = {item.episode: item for item in _load_video_meta(video_meta_path)}

    discarded: Counter[str] = Counter()
    candidates: list[ClipRecipe] = []
    for hook in hooks:
        if pause_check:
            pause_check()
        for breakpoint in breakpoints:
            if pause_check:
                pause_check()
            recipe = _build_recipe(
                hook=hook,
                breakpoint=breakpoint,
                coherence_by_pair=coherence_by_pair,
                poster_by_episode=poster_by_episode,
                meta_by_episode=meta_by_episode,
                settings=settings,
                discarded=discarded,
            )
            if recipe is not None:
                candidates.append(recipe)
        if pause_check:
            pause_check()

    candidates.sort(key=_recipe_priority_key)
    duration_valid_count = len(candidates)
    legal_candidate_count = duration_valid_count + discarded["duration_too_short"] + discarded["duration_too_long"]
    if pause_check:
        pause_check()
    if effective_target_count is not None:
        recipes, usage_summary = _select_target_recipes(
            candidates,
            hooks=hooks,
            breakpoints=breakpoints,
            target_count=effective_target_count,
            settings=settings,
            hook_usage_limits=hook_usage_limits,
            breakpoint_usage_limit=breakpoint_usage_limit,
            discarded=discarded,
            pause_check=pause_check,
        )
    else:
        if settings.overlap_dedupe_ratio > 0:
            candidates = _dedupe_recipes(candidates, settings=settings, discarded=discarded)
        capped = _cap_variants_per_episode(candidates, settings=settings, discarded=discarded)
        recipes = sorted(capped, key=_recipe_priority_key)[: settings.max_total_variants]
        usage_summary = _build_unbounded_usage_summary(
            recipes,
            total_candidates=len(candidates),
            settings=settings,
            hook_usage_limits=hook_usage_limits,
            breakpoint_usage_limit=breakpoint_usage_limit,
        )
        if len(capped) > len(recipes):
            discarded["global_variant_cap"] += len(capped) - len(recipes)

    usage_summary.update(
        _selection_diagnostics(
            candidates=recipes,
            legal_candidate_count=legal_candidate_count,
            duration_valid_count=duration_valid_count,
            overlap_rejected_count=discarded["overlap_dedupe"],
            target_count=effective_target_count,
        )
    )

    manifest = _build_review_manifest(recipes, settings=settings, discarded=discarded, usage_summary=usage_summary)
    _write_json(output_dir / "clip_recipes.json", [item.model_dump() for item in recipes])
    _write_json(output_dir / "review_manifest.json", manifest)
    _write_summary(output_dir / "variant_summary.md", recipes, manifest)
    return VariantStageResult(recipes=recipes, review_manifest=manifest, output_dir=output_dir)


def _select_target_recipes(
    candidates: list[ClipRecipe],
    *,
    hooks: list[HookCandidate],
    breakpoints: list[BreakpointCandidate],
    target_count: int,
    settings: VariantSettings,
    hook_usage_limits: dict[str, int] | None,
    breakpoint_usage_limit: int | None,
    discarded: Counter[str],
    pause_check: Callable[[], None] | None = None,
) -> tuple[list[ClipRecipe], dict[str, Any]]:
    target_count = max(1, int(target_count))
    effective_hook_limits = _effective_hook_usage_limits(settings, hook_usage_limits)
    effective_breakpoint_limit = _positive_usage_limit(
        breakpoint_usage_limit if breakpoint_usage_limit is not None else settings.breakpoint_usage_limit
    )
    hook_remaining = {hook.id: effective_hook_limits[str(hook.star)] for hook in hooks}
    breakpoint_remaining = {breakpoint.id: effective_breakpoint_limit for breakpoint in breakpoints}
    recipes_by_hook: dict[str, list[ClipRecipe]] = defaultdict(list)
    for recipe in candidates:
        recipes_by_hook[recipe.hook_id].append(recipe)
    for recipes in recipes_by_hook.values():
        recipes.sort(key=_hook_breakpoint_priority_key)

    hooks_in_order = sorted(hooks, key=_hook_priority_key)
    selected: list[ClipRecipe] = []
    used_pairs: set[tuple[str, str]] = set()
    stage_counts: Counter[str] = Counter()

    def consume(recipe: ClipRecipe, stage: str) -> None:
        selected.append(recipe)
        used_pairs.add((recipe.hook_id, recipe.breakpoint_id))
        hook_remaining[recipe.hook_id] -= 1
        breakpoint_remaining[recipe.breakpoint_id] -= 1
        stage_counts[stage] += 1

    if settings.overlap_dedupe_ratio > 0:
        while len(selected) < target_count:
            recipe = _best_diverse_recipe(
                candidates,
                selected=selected,
                hook_remaining=hook_remaining,
                breakpoint_remaining=breakpoint_remaining,
                used_pairs=used_pairs,
                overlap_threshold=settings.overlap_dedupe_ratio,
            )
            if recipe is None:
                break
            consume(recipe, "diversity_selection")
            if pause_check:
                pause_check()
        selected_ids = {recipe.id for recipe in selected}
        overlap_rejected = sum(
            1
            for recipe in candidates
            if recipe.id not in selected_ids
            and any(
                _overlap_ratio(recipe, selected_recipe) >= settings.overlap_dedupe_ratio
                for selected_recipe in selected
            )
        )
        discarded["overlap_dedupe"] += overlap_rejected
    else:
        for hook in hooks_in_order:
            if len(selected) >= target_count:
                break
            if hook_remaining.get(hook.id, 0) <= 0:
                continue
            recipe = _first_available_recipe(
                recipes_by_hook.get(hook.id, []),
                hook_remaining=hook_remaining,
                breakpoint_remaining=breakpoint_remaining,
                used_pairs=used_pairs,
            )
            if recipe is None:
                continue
            consume(recipe, "default_pairing")
            if pause_check:
                pause_check()

        for hook in hooks_in_order:
            if len(selected) >= target_count:
                break
            while len(selected) < target_count and hook_remaining.get(hook.id, 0) > 0:
                recipe = _first_available_recipe(
                    recipes_by_hook.get(hook.id, []),
                    hook_remaining=hook_remaining,
                    breakpoint_remaining=breakpoint_remaining,
                    used_pairs=used_pairs,
                )
                if recipe is None:
                    break
                consume(recipe, "usage_reuse")
                if pause_check:
                    pause_check()

    recipes = sorted(selected, key=_recipe_priority_key)
    shortfall_count = max(0, target_count - len(recipes))
    shortfall_reason = ""
    if shortfall_count:
        discarded["target_material_shortfall"] += shortfall_count
        shortfall_reason = _shortfall_reason(
            candidates=candidates,
            hooks=hooks,
            breakpoints=breakpoints,
            hook_remaining=hook_remaining,
            breakpoint_remaining=breakpoint_remaining,
            recipes_by_hook=recipes_by_hook,
            used_pairs=used_pairs,
            selected=selected,
            overlap_threshold=settings.overlap_dedupe_ratio,
        )

    usage_summary = {
        "mode": "target",
        "target_clip_count": target_count,
        "target_material_count": target_count,
        "generated_count": len(recipes),
        "shortfall_count": shortfall_count,
        "shortfall_reason": shortfall_reason,
        "stage_counts": dict(sorted(stage_counts.items())),
        "hook_usage_limits": effective_hook_limits,
        "breakpoint_usage_limit": effective_breakpoint_limit,
        "hook_usage_by_star": dict(sorted(Counter(str(recipe.hook_star) for recipe in recipes).items(), reverse=True)),
        "breakpoint_usage_by_star": dict(
            sorted(Counter(str(recipe.breakpoint_star) for recipe in recipes).items(), reverse=True)
        ),
        "remaining_hook_uses": sum(max(0, value) for value in hook_remaining.values()),
        "remaining_breakpoint_uses": sum(max(0, value) for value in breakpoint_remaining.values()),
        "usable_hook_count": len([hook for hook in hooks if recipes_by_hook.get(hook.id)]),
        "usable_breakpoint_count": len(
            {recipe.breakpoint_id for recipe in candidates if recipe.breakpoint_id in breakpoint_remaining}
        ),
        "total_legal_combinations": len(candidates),
    }
    return recipes, usage_summary


def _best_diverse_recipe(
    candidates: list[ClipRecipe],
    *,
    selected: list[ClipRecipe],
    hook_remaining: dict[str, int],
    breakpoint_remaining: dict[str, int],
    used_pairs: set[tuple[str, str]],
    overlap_threshold: float,
) -> ClipRecipe | None:
    eligible = [
        recipe
        for recipe in candidates
        if _recipe_is_selectable(
            recipe,
            selected=selected,
            hook_remaining=hook_remaining,
            breakpoint_remaining=breakpoint_remaining,
            used_pairs=used_pairs,
            overlap_threshold=overlap_threshold,
        )
    ]
    if not eligible:
        return None

    max_quality = max(recipe.priority_score for recipe in eligible) or 1.0
    start_usage = Counter(recipe.segments[0].episode for recipe in selected)
    end_usage = Counter(recipe.segments[-1].episode for recipe in selected)

    def selection_key(recipe: ClipRecipe) -> tuple:
        max_selected_overlap = max(
            (_overlap_ratio(recipe, selected_recipe) for selected_recipe in selected),
            default=0.0,
        )
        future_count = sum(
            1
            for other in eligible
            if other.id != recipe.id
            and not (
                other.hook_id == recipe.hook_id and hook_remaining.get(recipe.hook_id, 0) <= 1
            )
            and not (
                other.breakpoint_id == recipe.breakpoint_id
                and breakpoint_remaining.get(recipe.breakpoint_id, 0) <= 1
            )
            and _overlap_ratio(other, recipe) < overlap_threshold
        )
        future_flexibility = future_count / max(1, len(eligible) - 1)
        episode_novelty = (
            1 / (1 + start_usage[recipe.segments[0].episode])
            + 1 / (1 + end_usage[recipe.segments[-1].episode])
        ) / 2
        quality = recipe.priority_score / max_quality
        diversity = 1 - max_selected_overlap
        combined = 0.35 * quality + 0.20 * diversity + 0.15 * episode_novelty + 0.30 * future_flexibility
        return (combined, recipe.priority_score, -recipe.total_duration_ms, recipe.id)

    return max(eligible, key=selection_key)


def _recipe_is_selectable(
    recipe: ClipRecipe,
    *,
    selected: list[ClipRecipe],
    hook_remaining: dict[str, int],
    breakpoint_remaining: dict[str, int],
    used_pairs: set[tuple[str, str]],
    overlap_threshold: float,
) -> bool:
    if (recipe.hook_id, recipe.breakpoint_id) in used_pairs:
        return False
    if hook_remaining.get(recipe.hook_id, 0) <= 0:
        return False
    if breakpoint_remaining.get(recipe.breakpoint_id, 0) <= 0:
        return False
    return all(_overlap_ratio(recipe, selected_recipe) < overlap_threshold for selected_recipe in selected)


def _first_available_recipe(
    recipes: list[ClipRecipe],
    *,
    hook_remaining: dict[str, int],
    breakpoint_remaining: dict[str, int],
    used_pairs: set[tuple[str, str]],
) -> ClipRecipe | None:
    for recipe in recipes:
        pair = (recipe.hook_id, recipe.breakpoint_id)
        if pair in used_pairs:
            continue
        if hook_remaining.get(recipe.hook_id, 0) <= 0:
            continue
        if breakpoint_remaining.get(recipe.breakpoint_id, 0) <= 0:
            continue
        return recipe
    return None


def _shortfall_reason(
    *,
    candidates: list[ClipRecipe],
    hooks: list[HookCandidate],
    breakpoints: list[BreakpointCandidate],
    hook_remaining: dict[str, int],
    breakpoint_remaining: dict[str, int],
    recipes_by_hook: dict[str, list[ClipRecipe]],
    used_pairs: set[tuple[str, str]],
    selected: list[ClipRecipe],
    overlap_threshold: float,
) -> str:
    if not hooks:
        return "no_hook_candidates"
    if not breakpoints:
        return "no_breakpoint_candidates"
    if not candidates:
        return "no_legal_combinations"
    quota_eligible = [
        recipe
        for recipe in candidates
        if (recipe.hook_id, recipe.breakpoint_id) not in used_pairs
        and hook_remaining.get(recipe.hook_id, 0) > 0
        and breakpoint_remaining.get(recipe.breakpoint_id, 0) > 0
    ]
    if overlap_threshold > 0 and quota_eligible and not any(
        all(_overlap_ratio(recipe, selected_recipe) < overlap_threshold for selected_recipe in selected)
        for recipe in quota_eligible
    ):
        return "overlap_constraints_exhausted"
    remaining_hooks = [hook_id for hook_id, count in hook_remaining.items() if count > 0 and recipes_by_hook.get(hook_id)]
    remaining_breakpoints = [breakpoint_id for breakpoint_id, count in breakpoint_remaining.items() if count > 0]
    if not remaining_hooks and not remaining_breakpoints:
        return "hook_and_breakpoint_usage_exhausted"
    if not remaining_hooks:
        return "hook_usage_exhausted"
    if not remaining_breakpoints:
        return "breakpoint_usage_exhausted"
    for hook_id in remaining_hooks:
        for recipe in recipes_by_hook.get(hook_id, []):
            if (
                (recipe.hook_id, recipe.breakpoint_id) not in used_pairs
                and breakpoint_remaining.get(recipe.breakpoint_id, 0) > 0
            ):
                return "unknown_shortfall"
    return "no_unused_legal_combinations"


def _build_unbounded_usage_summary(
    recipes: list[ClipRecipe],
    *,
    total_candidates: int,
    settings: VariantSettings,
    hook_usage_limits: dict[str, int] | None,
    breakpoint_usage_limit: int | None,
) -> dict[str, Any]:
    return {
        "mode": "unbounded",
        "target_clip_count": None,
        "target_material_count": None,
        "generated_count": len(recipes),
        "shortfall_count": 0,
        "shortfall_reason": "",
        "stage_counts": {"legacy_selection": len(recipes)},
        "hook_usage_limits": _effective_hook_usage_limits(settings, hook_usage_limits),
        "breakpoint_usage_limit": _positive_usage_limit(
            breakpoint_usage_limit if breakpoint_usage_limit is not None else settings.breakpoint_usage_limit
        ),
        "total_legal_combinations": total_candidates,
    }


def _selection_diagnostics(
    *,
    candidates: list[ClipRecipe],
    legal_candidate_count: int,
    duration_valid_count: int,
    overlap_rejected_count: int,
    target_count: int | None,
) -> dict[str, Any]:
    hook_usage = Counter(recipe.hook_id for recipe in candidates)
    breakpoint_usage = Counter(recipe.breakpoint_id for recipe in candidates)
    selected_count = len(candidates)
    return {
        "legal_candidate_count": legal_candidate_count,
        "duration_valid_count": duration_valid_count,
        "overlap_rejected_count": overlap_rejected_count,
        "selected_count": selected_count,
        "unique_hook_count": len(hook_usage),
        "unique_breakpoint_count": len(breakpoint_usage),
        "shortfall": max(0, (target_count or selected_count) - selected_count),
        "hook_usage_by_id": dict(sorted(hook_usage.items())),
        "breakpoint_usage_by_id": dict(sorted(breakpoint_usage.items())),
    }


def _effective_hook_usage_limits(settings: VariantSettings, override: dict[str, int] | None) -> dict[str, int]:
    raw: dict[str, Any] = {str(star): 1 for star in range(1, 6)}
    raw.update({str(key): value for key, value in (settings.hook_usage_limits or {}).items()})
    if override:
        raw.update({str(key): value for key, value in override.items()})
    return {str(star): _positive_usage_limit(raw.get(str(star), 1)) for star in range(1, 6)}


def _positive_usage_limit(value: Any) -> int:
    try:
        parsed = int(value if value not in (None, "") else 1)
    except (TypeError, ValueError):
        parsed = 1
    return max(1, parsed)


def _hook_priority_key(hook: HookCandidate) -> tuple:
    return (-hook.star, hook.episode, hook.time_ms, hook.id)


def _hook_breakpoint_priority_key(recipe: ClipRecipe) -> tuple:
    first = recipe.segments[0]
    last = recipe.segments[-1]
    return (
        -recipe.breakpoint_star,
        last.episode,
        last.end_ms,
        first.episode,
        first.start_ms,
        -recipe.priority_score,
        recipe.review_status != "auto_pass",
        recipe.id,
    )


def _build_recipe(
    *,
    hook: HookCandidate,
    breakpoint: BreakpointCandidate,
    coherence_by_pair: dict[tuple[int, int], CoherenceCheck],
    poster_by_episode: dict[int, PosterFrameSegment],
    meta_by_episode: dict[int, VideoMeta],
    settings: VariantSettings,
    discarded: Counter[str],
) -> ClipRecipe | None:
    if breakpoint.episode < hook.episode:
        discarded["breakpoint_before_hook_episode"] += 1
        return None
    if breakpoint.episode - hook.episode > settings.max_episode_span:
        discarded["episode_span_exceeded"] += 1
        return None
    if breakpoint.episode == hook.episode and breakpoint.time_ms <= hook.time_ms:
        discarded["breakpoint_before_hook_time"] += 1
        return None

    coherence = coherence_by_pair.get((hook.episode, breakpoint.episode))
    if coherence is None:
        coherence_score = 1
        coherence_factor = 0.5
        coherence_status = "needs_review"
        coherence_reasons = ["missing_coherence_check"]
    else:
        coherence_score = coherence.coherence_score
        coherence_factor = coherence.coherence_factor
        coherence_status = coherence.review_status
        coherence_reasons = coherence.review_reasons

    segments = _build_segments(
        hook=hook,
        breakpoint=breakpoint,
        poster_by_episode=poster_by_episode,
        meta_by_episode=meta_by_episode,
        settings=settings,
        discarded=discarded,
    )
    if not segments:
        return None
    total_duration_ms = sum(segment.end_ms - segment.start_ms for segment in segments)
    duration_tier = _duration_tier(total_duration_ms, settings=settings)
    if duration_tier is None:
        if total_duration_ms < _minimum_clip_duration_ms(settings):
            discarded["duration_too_short"] += 1
        else:
            discarded["duration_too_long"] += 1
        return None

    review_reasons: list[str] = []
    if breakpoint.episode != hook.episode:
        review_reasons.append("cross_episode")
    if hook.needs_visual_confirm:
        review_reasons.append("needs_visual_confirm")
    if coherence_status == "needs_review":
        review_reasons.extend(coherence_reasons)
    review_reasons = _unique(review_reasons)
    review_status = "needs_review" if review_reasons else "auto_pass"

    return ClipRecipe(
        id=f"recipe_{hook.id}__{breakpoint.id}",
        hook_id=hook.id,
        breakpoint_id=breakpoint.id,
        hook_star=hook.star,
        breakpoint_star=breakpoint.star,
        method="straight",
        segments=segments,
        total_duration_ms=total_duration_ms,
        duration_tier=duration_tier,
        priority_score=round(
            hook.star * breakpoint.star * _duration_weight(duration_tier) * coherence_factor,
            4,
        ),
        coherence_score=coherence_score,
        review_status=review_status,
        review_reasons=review_reasons,
    )


def _build_segments(
    *,
    hook: HookCandidate,
    breakpoint: BreakpointCandidate,
    poster_by_episode: dict[int, PosterFrameSegment],
    meta_by_episode: dict[int, VideoMeta],
    settings: VariantSettings,
    discarded: Counter[str],
) -> list[ClipSegment] | None:
    segments: list[ClipSegment] = []
    for episode in range(hook.episode, breakpoint.episode + 1):
        meta = meta_by_episode.get(episode)
        if meta is None:
            discarded["missing_video_meta"] += 1
            return None
        head_skip_end = _episode_head_skip_end_ms(
            poster_by_episode.get(episode),
            meta,
            settings=settings,
        )
        if episode == hook.episode and episode == breakpoint.episode:
            start_ms = max(hook.time_ms, head_skip_end)
            end_ms = min(breakpoint.time_ms, meta.duration_ms)
        elif episode == hook.episode:
            start_ms = max(hook.time_ms, head_skip_end)
            end_ms = meta.duration_ms
        elif episode == breakpoint.episode:
            start_ms = head_skip_end
            end_ms = min(breakpoint.time_ms, meta.duration_ms)
        else:
            start_ms = head_skip_end
            end_ms = meta.duration_ms
        if end_ms <= start_ms:
            discarded["invalid_segment_bounds"] += 1
            return None
        segments.append(ClipSegment(episode=episode, start_ms=start_ms, end_ms=end_ms))
    return segments


def _dedupe_recipes(
    recipes: list[ClipRecipe],
    *,
    settings: VariantSettings,
    discarded: Counter[str],
) -> list[ClipRecipe]:
    kept: list[ClipRecipe] = []
    seen_pairs: set[tuple[str, str]] = set()
    for recipe in recipes:
        pair_key = (recipe.hook_id, recipe.breakpoint_id)
        if pair_key in seen_pairs:
            discarded["duplicate_hook_breakpoint_pair"] += 1
            continue
        if any(
            abs(recipe.total_duration_ms - kept_recipe.total_duration_ms) < settings.same_pair_duration_slop_ms
            and pair_key == (kept_recipe.hook_id, kept_recipe.breakpoint_id)
            for kept_recipe in kept
        ):
            discarded["same_pair_duration_slop"] += 1
            continue
        if any(_overlap_ratio(recipe, kept_recipe) >= settings.overlap_dedupe_ratio for kept_recipe in kept):
            discarded["overlap_dedupe"] += 1
            continue
        seen_pairs.add(pair_key)
        kept.append(recipe)
    return kept


def _cap_variants_per_episode(
    recipes: list[ClipRecipe],
    *,
    settings: VariantSettings,
    discarded: Counter[str],
) -> list[ClipRecipe]:
    by_episode: dict[int, list[ClipRecipe]] = defaultdict(list)
    for recipe in recipes:
        by_episode[recipe.segments[0].episode].append(recipe)

    kept: list[ClipRecipe] = []
    for _episode, episode_recipes in by_episode.items():
        selected = sorted(episode_recipes, key=_recipe_priority_key)[: settings.max_variants_per_episode]
        kept.extend(selected)
        if len(episode_recipes) > len(selected):
            discarded["episode_variant_cap"] += len(episode_recipes) - len(selected)
    return kept


def _overlap_ratio(left: ClipRecipe, right: ClipRecipe) -> float:
    left_duration = max(1, left.total_duration_ms)
    right_duration = max(1, right.total_duration_ms)
    intersection = 0
    for left_segment in left.segments:
        for right_segment in right.segments:
            if left_segment.episode != right_segment.episode:
                continue
            start = max(left_segment.start_ms, right_segment.start_ms)
            end = min(left_segment.end_ms, right_segment.end_ms)
            if end > start:
                intersection += end - start
    return intersection / min(left_duration, right_duration)


def _limit_per_episode(items: list[HookCandidate] | list[BreakpointCandidate], *, limit: int):
    by_episode: dict[int, list[Any]] = defaultdict(list)
    for item in items:
        by_episode[item.episode].append(item)
    limited: list[Any] = []
    for episode_items in by_episode.values():
        limited.extend(sorted(episode_items, key=lambda item: (-item.star, item.time_ms, item.id))[:limit])
    return sorted(limited, key=lambda item: (item.episode, -item.star, item.time_ms, item.id))


def _duration_tier(total_duration_ms: int, *, settings: VariantSettings) -> str | None:
    if total_duration_ms < _minimum_clip_duration_ms(settings) or total_duration_ms > settings.max_duration_ms:
        return None
    if total_duration_ms <= 90_000:
        return "S"
    if total_duration_ms <= 4 * 60 * 1000:
        return "M"
    if total_duration_ms <= 8 * 60 * 1000:
        return "L"
    return "XL"


def _minimum_clip_duration_ms(settings: VariantSettings) -> int:
    return max(settings.min_duration_ms, int(round(settings.min_clip_duration_sec * 1000)))


def _duration_weight(duration_tier: str) -> float:
    return {"S": 1.2, "M": 1.5, "L": 1.0, "XL": 0.8}[duration_tier]


def _episode_head_skip_end_ms(
    segment: PosterFrameSegment | None,
    meta: VideoMeta,
    *,
    settings: VariantSettings,
) -> int:
    fixed_skip_ms = 0
    if settings.fixed_head_trim_frames:
        fixed_skip_ms = int(round(settings.fixed_head_trim_frames * 1000 / max(meta.fps, 0.001)))
    detected_skip_ms = segment.end_ms if segment is not None and segment.should_skip else 0
    return min(meta.duration_ms, max(0, fixed_skip_ms, detected_skip_ms))


def _recipe_priority_key(recipe: ClipRecipe) -> tuple:
    first = recipe.segments[0]
    last = recipe.segments[-1]
    return (
        -recipe.hook_star,
        -recipe.breakpoint_star,
        first.episode,
        first.start_ms,
        last.episode,
        last.end_ms,
        -recipe.priority_score,
        recipe.review_status != "auto_pass",
        recipe.id,
    )


def _build_review_manifest(
    recipes: list[ClipRecipe],
    *,
    settings: VariantSettings,
    discarded: Counter[str],
    usage_summary: dict[str, Any],
) -> dict[str, Any]:
    status_counts = Counter(recipe.review_status for recipe in recipes)
    tier_counts = Counter(recipe.duration_tier for recipe in recipes)
    review_queue = sorted(
        recipes,
        key=lambda item: (
            item.review_status != "needs_review",
            -item.priority_score,
            item.id,
        ),
    )[: settings.review_queue_limit]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_recipes": len(recipes),
        "review_queue_limit": settings.review_queue_limit,
        "counts": {
            "by_status": dict(sorted(status_counts.items())),
            "by_duration_tier": dict(sorted(tier_counts.items())),
            "discarded": dict(sorted(discarded.items())),
        },
        "generation": usage_summary,
        "quality": {"min_clip_duration_sec": settings.min_clip_duration_sec},
        "review_queue": [recipe.id for recipe in review_queue],
        "recipes": [recipe.model_dump() for recipe in recipes],
    }


def _write_summary(path: Path, recipes: list[ClipRecipe], manifest: dict[str, Any]) -> None:
    generation = manifest.get("generation") or {}
    target = generation.get("target_clip_count", generation.get("target_material_count"))
    shortfall = int(generation.get("shortfall_count") or 0)
    lines = [
        "# Variant Stage Summary",
        "",
        f"- Clip recipes: {len(recipes)}",
        f"- Target clip count: {target if target is not None else 'not set'}",
        f"- Auto pass: {sum(1 for item in recipes if item.review_status == 'auto_pass')}",
        f"- Needs review: {sum(1 for item in recipes if item.review_status == 'needs_review')}",
        f"- Review queue: {len(manifest['review_queue'])}",
        f"- Shortfall: {shortfall}",
    ]
    if shortfall:
        lines.append(f"- Shortfall reason: {generation.get('shortfall_reason') or 'unknown'}")
    stage_counts = generation.get("stage_counts") or {}
    if stage_counts:
        lines.append(f"- Generation stages: {json.dumps(stage_counts, ensure_ascii=False, sort_keys=True)}")
    lines.extend(
        [
            "",
            "## Discarded Candidates",
            "",
            "| Reason | Count |",
            "|---|---:|",
        ]
    )
    discarded = manifest["counts"]["discarded"]
    if discarded:
        for reason, count in discarded.items():
            lines.append(f"| {reason} | {count} |")
    else:
        lines.append("| none | 0 |")

    lines.extend(
        [
            "",
            "## Top Recipes",
            "",
            "| Rank | Score | Status | Tier | Duration | Hook | Breakpoint | Segments | Reasons |",
            "|---:|---:|---|---|---:|---|---|---|---|",
        ]
    )
    for rank, recipe in enumerate(recipes[:50], start=1):
        lines.append(
            f"| {rank} | {recipe.priority_score:.2f} | {recipe.review_status} | {recipe.duration_tier} | "
            f"{recipe.total_duration_ms / 1000:.1f}s | {recipe.hook_id} | {recipe.breakpoint_id} | "
            f"{_format_segments(recipe.segments)} | {', '.join(recipe.review_reasons)} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _format_segments(segments: list[ClipSegment]) -> str:
    return "<br>".join(
        f"ep{segment.episode:02d} {segment.start_ms / 1000:.2f}-{segment.end_ms / 1000:.2f}s"
        for segment in segments
    )


def _load_hooks(path: Path) -> list[HookCandidate]:
    return [HookCandidate(**item) for item in json.loads(path.read_text(encoding="utf-8"))]


def _load_breakpoints(path: Path) -> list[BreakpointCandidate]:
    return [BreakpointCandidate(**item) for item in json.loads(path.read_text(encoding="utf-8"))]


def _load_coherence_checks(path: Path) -> list[CoherenceCheck]:
    return [CoherenceCheck(**item) for item in json.loads(path.read_text(encoding="utf-8"))]


def _load_poster_segments(path: Path) -> list[PosterFrameSegment]:
    return [PosterFrameSegment(**item) for item in json.loads(path.read_text(encoding="utf-8"))]


def _load_video_meta(path: Path) -> list[VideoMeta]:
    return [VideoMeta(**item) for item in json.loads(path.read_text(encoding="utf-8"))]


def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result
