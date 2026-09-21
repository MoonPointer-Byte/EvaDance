from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yaml
from pydantic import BaseModel, ConfigDict, Field

from slicer.detection_utils import load_episode_subtitles
from slicer.llm_client import LLMClient
from slicer.models import (
    BreakpointCandidate,
    CoherenceCheck,
    EpisodeStoryTag,
    EpisodeSubtitle,
    HookCandidate,
    SubtitleLine,
)


class CoherenceSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    max_episode_span: int = Field(default=5, ge=0)
    min_pass_score: int = Field(default=7, ge=1, le=10)
    use_llm_story_tags: bool = True
    use_llm_pair_scores: bool = True
    max_pair_context_lines: int = Field(default=12, ge=2)
    top_terms: int = Field(default=8, ge=1)
    cache_filename: str = "coherence_cache.json"


@dataclass
class CoherenceStageResult:
    story_tags: list[EpisodeStoryTag]
    checks: list[CoherenceCheck]
    output_dir: Path


_STOPWORDS = {
    "about",
    "after",
    "again",
    "actually",
    "also",
    "and",
    "anyone",
    "are",
    "away",
    "baby",
    "been",
    "before",
    "being",
    "blood",
    "bring",
    "but",
    "can",
    "come",
    "did",
    "die",
    "died",
    "doing",
    "don",
    "dont",
    "don't",
    "down",
    "even",
    "for",
    "from",
    "get",
    "going",
    "got",
    "had",
    "has",
    "have",
    "her",
    "here",
    "him",
    "his",
    "how",
    "into",
    "im",
    "i'm",
    "isn",
    "isn't",
    "its",
    "it's",
    "just",
    "know",
    "left",
    "like",
    "longer",
    "more",
    "need",
    "now",
    "off",
    "one",
    "only",
    "our",
    "out",
    "over",
    "put",
    "right",
    "said",
    "say",
    "see",
    "she",
    "show",
    "some",
    "than",
    "that",
    "the",
    "them",
    "then",
    "there",
    "they",
    "thing",
    "think",
    "this",
    "tonight",
    "too",
    "was",
    "what",
    "when",
    "while",
    "who",
    "why",
    "will",
    "with",
    "you",
    "your",
    "youre",
    "you're",
}

_CHARACTER_HINTS = {
    "mateo": "Mateo",
    "serafina": "Serafina",
    "matteo": "Matteo",
    "vincenzo": "Vincenzo",
    "moratti": "Moratti",
}

_NON_PERSON_TITLE_WORDS = {
    "Club",
    "Family",
    "Inferno",
    "Leaving",
    "Nothing",
    "Party",
    "Searching",
    "Someone",
}


def load_coherence_settings(path: Path = Path("config/settings.yaml")) -> CoherenceSettings:
    if not path.exists():
        return CoherenceSettings()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return CoherenceSettings(**(data.get("coherence") or {}))


def run_coherence_stage(
    *,
    subtitle_dir: Path,
    hook_candidates_path: Path,
    breakpoint_candidates_path: Path,
    output_dir: Path,
    settings: CoherenceSettings,
    llm_client: LLMClient | None = None,
    pause_check: Callable[[], None] | None = None,
) -> CoherenceStageResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    if pause_check:
        pause_check()
    subtitles = load_episode_subtitles(subtitle_dir)
    subtitle_by_episode = {item.episode: item for item in subtitles}
    hooks = _load_hooks(hook_candidates_path)
    breakpoints = _load_breakpoints(breakpoint_candidates_path)
    cache_path = output_dir / settings.cache_filename
    cache = _read_cache(cache_path)

    story_tags = []
    for episode_subtitle in subtitles:
        if pause_check:
            pause_check()
        story_tags.append(_build_story_tag(episode_subtitle=episode_subtitle, settings=settings, llm_client=llm_client))
        if pause_check:
            pause_check()
    story_by_episode = {item.episode: item for item in story_tags}

    episode_pairs = _candidate_episode_pairs(
        hooks=hooks,
        breakpoints=breakpoints,
        max_episode_span=settings.max_episode_span,
    )
    checks: list[CoherenceCheck] = []
    updated_cache: dict[str, dict[str, Any]] = dict(cache)
    for hook_episode, breakpoint_episode in episode_pairs:
        if pause_check:
            pause_check()
        cache_key = _pair_id(hook_episode, breakpoint_episode)
        cached = updated_cache.get(cache_key)
        if cached:
            checks.append(CoherenceCheck(**cached))
            continue

        check = _score_pair(
            hook_episode=hook_episode,
            breakpoint_episode=breakpoint_episode,
            subtitles=subtitle_by_episode,
            story_tags=story_by_episode,
            settings=settings,
            llm_client=llm_client,
        )
        updated_cache[cache_key] = check.model_dump()
        checks.append(check)
        if pause_check:
            pause_check()

    checks = sorted(checks, key=lambda item: (item.hook_episode, item.breakpoint_episode))
    _write_json(output_dir / "episode_story_tags.json", [item.model_dump() for item in story_tags])
    _write_json(output_dir / "coherence_checks.json", [item.model_dump() for item in checks])
    _write_json(cache_path, updated_cache)
    _write_summary(output_dir / "coherence_summary.md", story_tags, checks)
    return CoherenceStageResult(story_tags=story_tags, checks=checks, output_dir=output_dir)


def _load_hooks(path: Path) -> list[HookCandidate]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [HookCandidate(**item) for item in data]


def _load_breakpoints(path: Path) -> list[BreakpointCandidate]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [BreakpointCandidate(**item) for item in data]


def _candidate_episode_pairs(
    *,
    hooks: list[HookCandidate],
    breakpoints: list[BreakpointCandidate],
    max_episode_span: int,
) -> list[tuple[int, int]]:
    pairs: set[tuple[int, int]] = set()
    for hook in hooks:
        for breakpoint in breakpoints:
            if breakpoint.episode < hook.episode:
                continue
            if breakpoint.episode - hook.episode > max_episode_span:
                continue
            if breakpoint.episode == hook.episode and breakpoint.time_ms <= hook.time_ms:
                continue
            pairs.add((hook.episode, breakpoint.episode))
    return sorted(pairs)


def _build_story_tag(
    *,
    episode_subtitle: EpisodeSubtitle,
    settings: CoherenceSettings,
    llm_client: LLMClient | None,
) -> EpisodeStoryTag:
    if settings.use_llm_story_tags and llm_client:
        try:
            return _build_story_tag_with_llm(episode_subtitle, llm_client)
        except Exception:
            pass
    return _build_story_tag_heuristic(episode_subtitle, settings)


def _build_story_tag_with_llm(episode_subtitle: EpisodeSubtitle, llm_client: LLMClient) -> EpisodeStoryTag:
    transcript = _episode_transcript(episode_subtitle.lines, limit_chars=3000)
    response = llm_client.chat_json(
        system=(
            "You label short-drama episodes for clip continuity. "
            "Return only JSON with summary, main_line, key_characters."
        ),
        user=(
            f"Episode {episode_subtitle.episode} transcript:\n{transcript}\n\n"
            "Summarize the plot in one sentence, identify the main story line in one phrase, "
            "and list recurring character names only."
        ),
    )
    return EpisodeStoryTag(
        episode=episode_subtitle.episode,
        summary=str(response.get("summary", "")).strip(),
        main_line=str(response.get("main_line", "")).strip(),
        key_characters=[str(item).strip() for item in response.get("key_characters", []) if str(item).strip()],
    )


def _build_story_tag_heuristic(episode_subtitle: EpisodeSubtitle, settings: CoherenceSettings) -> EpisodeStoryTag:
    lines = episode_subtitle.lines
    summary_lines = lines[:2] + lines[-2:] if len(lines) > 4 else lines
    summary = _squash(" ".join(line.text for line in summary_lines), max_chars=240)
    keywords = _top_keywords(_episode_text(lines), limit=settings.top_terms)
    characters = _extract_characters(_episode_text(lines))
    if keywords:
        main_line = ", ".join(keywords[:5])
    elif summary:
        main_line = _squash(summary, max_chars=80)
    else:
        main_line = "No dialogue context"
    return EpisodeStoryTag(
        episode=episode_subtitle.episode,
        summary=summary,
        main_line=main_line,
        key_characters=characters,
    )


def _score_pair(
    *,
    hook_episode: int,
    breakpoint_episode: int,
    subtitles: dict[int, EpisodeSubtitle],
    story_tags: dict[int, EpisodeStoryTag],
    settings: CoherenceSettings,
    llm_client: LLMClient | None,
) -> CoherenceCheck:
    if hook_episode == breakpoint_episode:
        return CoherenceCheck(
            id=_pair_id(hook_episode, breakpoint_episode),
            hook_episode=hook_episode,
            breakpoint_episode=breakpoint_episode,
            episode_span=0,
            coherence_score=10,
            coherence_factor=1.0,
            method="single_episode",
            review_status="auto_pass",
            review_reasons=[],
            shared_characters=story_tags.get(hook_episode, _empty_tag(hook_episode)).key_characters,
            shared_keywords=_top_keywords(_episode_text(subtitles.get(hook_episode, _empty_subtitle(hook_episode)).lines), 5),
            evidence="Single-episode clip; no cross-episode continuity risk.",
        )

    if settings.use_llm_pair_scores and llm_client:
        try:
            return _score_pair_with_llm(
                hook_episode=hook_episode,
                breakpoint_episode=breakpoint_episode,
                subtitles=subtitles,
                story_tags=story_tags,
                settings=settings,
                llm_client=llm_client,
            )
        except Exception:
            fallback = _score_pair_heuristic(
                hook_episode=hook_episode,
                breakpoint_episode=breakpoint_episode,
                subtitles=subtitles,
                story_tags=story_tags,
                settings=settings,
            )
            return fallback.model_copy(update={"method": "heuristic_after_llm_error"})

    return _score_pair_heuristic(
        hook_episode=hook_episode,
        breakpoint_episode=breakpoint_episode,
        subtitles=subtitles,
        story_tags=story_tags,
        settings=settings,
    )


def _score_pair_with_llm(
    *,
    hook_episode: int,
    breakpoint_episode: int,
    subtitles: dict[int, EpisodeSubtitle],
    story_tags: dict[int, EpisodeStoryTag],
    settings: CoherenceSettings,
    llm_client: LLMClient,
) -> CoherenceCheck:
    hook_tag = story_tags.get(hook_episode, _empty_tag(hook_episode))
    breakpoint_tag = story_tags.get(breakpoint_episode, _empty_tag(breakpoint_episode))
    context = _pair_context(
        hook_episode=hook_episode,
        breakpoint_episode=breakpoint_episode,
        subtitles=subtitles,
        max_lines=settings.max_pair_context_lines,
    )
    response = llm_client.chat_json(
        system=(
            "You score whether two short-drama episodes can be spliced into one coherent clip. "
            "Return JSON with score integer 1-10, reasons array, shared_characters array, shared_keywords array, evidence string."
        ),
        user=(
            f"Hook episode tag: {hook_tag.model_dump()}\n"
            f"Breakpoint episode tag: {breakpoint_tag.model_dump()}\n"
            f"Dialogue context:\n{context}\n\n"
            "Score 7 or above only when the story remains understandable after cross-episode stitching."
        ),
    )
    score = _clamp_score(response.get("score", 1))
    reasons = [str(item).strip() for item in response.get("reasons", []) if str(item).strip()]
    return CoherenceCheck(
        id=_pair_id(hook_episode, breakpoint_episode),
        hook_episode=hook_episode,
        breakpoint_episode=breakpoint_episode,
        episode_span=breakpoint_episode - hook_episode,
        coherence_score=score,
        coherence_factor=_coherence_factor(score),
        method="llm",
        review_status="auto_pass" if score >= settings.min_pass_score else "needs_review",
        review_reasons=reasons,
        shared_characters=[
            str(item).strip() for item in response.get("shared_characters", []) if str(item).strip()
        ],
        shared_keywords=[str(item).strip() for item in response.get("shared_keywords", []) if str(item).strip()],
        evidence=str(response.get("evidence", "")).strip(),
    )


def _score_pair_heuristic(
    *,
    hook_episode: int,
    breakpoint_episode: int,
    subtitles: dict[int, EpisodeSubtitle],
    story_tags: dict[int, EpisodeStoryTag],
    settings: CoherenceSettings,
) -> CoherenceCheck:
    span = breakpoint_episode - hook_episode
    hook_tag = story_tags.get(hook_episode, _empty_tag(hook_episode))
    breakpoint_tag = story_tags.get(breakpoint_episode, _empty_tag(breakpoint_episode))
    hook_text = _episode_text(subtitles.get(hook_episode, _empty_subtitle(hook_episode)).lines)
    breakpoint_text = _episode_text(subtitles.get(breakpoint_episode, _empty_subtitle(breakpoint_episode)).lines)
    shared_characters = _shared_items(hook_tag.key_characters, breakpoint_tag.key_characters)
    shared_keywords = _shared_items(
        _top_keywords(hook_text, settings.top_terms),
        _top_keywords(breakpoint_text, settings.top_terms),
    )

    score = 6
    reasons: list[str] = []
    if span == 1:
        score += 1
    elif span <= 3:
        score += 0
    else:
        score -= 1
        reasons.append("wide_episode_gap")

    if shared_characters:
        score += min(2, len(shared_characters))
    else:
        reasons.append("no_shared_character_detected")
        score -= 1

    if shared_keywords:
        score += 1
    else:
        reasons.append("low_story_keyword_overlap")

    if len(hook_text.split()) < 8 or len(breakpoint_text.split()) < 8:
        reasons.append("sparse_dialogue_context")
        score -= 1

    score = _clamp_score(score)
    if score < settings.min_pass_score and "manual_continuity_review" not in reasons:
        reasons.append("manual_continuity_review")

    return CoherenceCheck(
        id=_pair_id(hook_episode, breakpoint_episode),
        hook_episode=hook_episode,
        breakpoint_episode=breakpoint_episode,
        episode_span=span,
        coherence_score=score,
        coherence_factor=_coherence_factor(score),
        method="heuristic",
        review_status="auto_pass" if score >= settings.min_pass_score else "needs_review",
        review_reasons=reasons,
        shared_characters=shared_characters,
        shared_keywords=shared_keywords,
        evidence=_pair_context(
            hook_episode=hook_episode,
            breakpoint_episode=breakpoint_episode,
            subtitles=subtitles,
            max_lines=min(6, settings.max_pair_context_lines),
        ),
    )


def _read_cache(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): value for key, value in data.items() if isinstance(value, dict)}


def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_summary(path: Path, story_tags: list[EpisodeStoryTag], checks: list[CoherenceCheck]) -> None:
    lines = [
        "# Coherence Stage Summary",
        "",
        f"- Story tags: {len(story_tags)}",
        f"- Episode-pair checks: {len(checks)}",
        f"- Auto pass: {sum(1 for item in checks if item.review_status == 'auto_pass')}",
        f"- Needs review: {sum(1 for item in checks if item.review_status == 'needs_review')}",
        "",
        "## Episode Story Tags",
        "",
        "| Episode | Characters | Main Line | Summary |",
        "|---:|---|---|---|",
    ]
    for tag in story_tags:
        lines.append(
            f"| {tag.episode:02d} | {', '.join(tag.key_characters)} | "
            f"{_markdown_cell(tag.main_line)} | {_markdown_cell(tag.summary)} |"
        )

    lines.extend(
        [
            "",
            "## Coherence Checks",
            "",
            "| Hook Ep | Breakpoint Ep | Span | Score | Factor | Status | Shared Characters | Shared Keywords | Reasons |",
            "|---:|---:|---:|---:|---:|---|---|---|---|",
        ]
    )
    for item in checks:
        lines.append(
            f"| {item.hook_episode:02d} | {item.breakpoint_episode:02d} | {item.episode_span} | "
            f"{item.coherence_score} | {item.coherence_factor:.2f} | {item.review_status} | "
            f"{', '.join(item.shared_characters)} | {', '.join(item.shared_keywords[:6])} | "
            f"{', '.join(item.review_reasons)} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _pair_id(hook_episode: int, breakpoint_episode: int) -> str:
    return f"coh_ep{hook_episode:02d}_to_ep{breakpoint_episode:02d}"


def _episode_text(lines: list[SubtitleLine]) -> str:
    return " ".join(line.text for line in lines)


def _episode_transcript(lines: list[SubtitleLine], *, limit_chars: int) -> str:
    transcript = "\n".join(
        f"{line.start_ms / 1000:.2f}-{line.end_ms / 1000:.2f}: {line.text}" for line in lines
    )
    return transcript[:limit_chars]


def _pair_context(
    *,
    hook_episode: int,
    breakpoint_episode: int,
    subtitles: dict[int, EpisodeSubtitle],
    max_lines: int,
) -> str:
    parts: list[str] = []
    for episode in range(hook_episode, breakpoint_episode + 1):
        episode_subtitle = subtitles.get(episode)
        if not episode_subtitle:
            continue
        selected = _select_context_lines(episode_subtitle.lines, max_lines=max_lines)
        text = " ".join(line.text for line in selected)
        parts.append(f"EP{episode:02d}: {_squash(text, max_chars=420)}")
    return "\n".join(parts)


def _select_context_lines(lines: list[SubtitleLine], *, max_lines: int) -> list[SubtitleLine]:
    if len(lines) <= max_lines:
        return lines
    edge = max(1, max_lines // 3)
    middle_count = max_lines - edge * 2
    midpoint = len(lines) // 2
    middle_start = max(edge, midpoint - middle_count // 2)
    middle = lines[middle_start : middle_start + middle_count]
    return lines[:edge] + middle + lines[-edge:]


def _extract_characters(text: str) -> list[str]:
    found: dict[str, str] = {}
    lowered = text.lower()
    for token, display in _CHARACTER_HINTS.items():
        if re.search(rf"\b{re.escape(token)}\b", lowered):
            found[display.lower()] = display
    for match in re.finditer(r"\b[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})?\b", text):
        value = match.group(0)
        words = value.split()
        normalized = value.lower()
        first = normalized.split()[0]
        if first in _STOPWORDS or first in {"think", "from", "only", "then", "there"}:
            continue
        if len(words) == 1 and normalized not in found:
            continue
        if any(word in _NON_PERSON_TITLE_WORDS for word in words):
            continue
        found[normalized] = value
    return sorted(found.values(), key=lambda value: value.lower())[:8]


def _top_keywords(text: str, limit: int) -> list[str]:
    words = [
        word
        for word in re.findall(r"[a-zA-Z][a-zA-Z']{2,}", text.lower())
        if word.replace("'", "") not in _STOPWORDS
    ]
    counts = Counter(words)
    return [word for word, _count in counts.most_common(limit)]


def _shared_items(left: list[str], right: list[str]) -> list[str]:
    right_by_norm = {_norm(item): item for item in right}
    shared: list[str] = []
    for item in left:
        norm = _norm(item)
        if norm in right_by_norm and item not in shared:
            shared.append(item)
    return shared


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _coherence_factor(score: int) -> float:
    if score >= 9:
        return 1.0
    if score >= 7:
        return 0.9
    if score >= 5:
        return 0.7
    return 0.5


def _clamp_score(value: object) -> int:
    try:
        score = int(value)
    except (TypeError, ValueError):
        score = 1
    return max(1, min(10, score))


def _squash(text: str, *, max_chars: int) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= max_chars:
        return clean
    return clean[: max(0, max_chars - 3)].rstrip() + "..."


def _markdown_cell(value: str) -> str:
    return value.replace("|", "\\|")


def _empty_tag(episode: int) -> EpisodeStoryTag:
    return EpisodeStoryTag(episode=episode, summary="", main_line="", key_characters=[])


def _empty_subtitle(episode: int) -> EpisodeSubtitle:
    return EpisodeSubtitle(episode=episode, lines=[], subtitle_missing=True, subtitle_source="asr")
