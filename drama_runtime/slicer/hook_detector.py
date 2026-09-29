from __future__ import annotations

from pathlib import Path

from slicer.detection_utils import (
    clamp_star,
    contains_any,
    find_keyword_groups,
    find_keywords,
    join_text,
    lines_in_window,
    load_yaml,
    stable_id,
)
from slicer.models import EpisodeSubtitle, HookCandidate, SubtitleLine


class HookDetector:
    def __init__(self, rules_path: Path) -> None:
        self.rules = load_yaml(rules_path)
        self.patterns = self.rules.get("patterns", {})
        self.strong_keywords = self.rules.get("strong_tension_keywords", [])
        self.weak_keywords = self.rules.get("weak_tension_keywords", [])

    def detect_episode(self, episode_subtitle: EpisodeSubtitle) -> list[HookCandidate]:
        candidates: list[HookCandidate] = []
        for line in episode_subtitle.lines:
            candidates.extend(self._detect_text_hooks(episode_subtitle, line))
        candidates.extend(self._detect_visual_hooks(episode_subtitle))
        return sorted(_dedupe_hooks(candidates), key=lambda item: (-item.star, item.episode, item.time_ms))

    def _detect_text_hooks(self, episode_subtitle: EpisodeSubtitle, line: SubtitleLine) -> list[HookCandidate]:
        candidates: list[HookCandidate] = []
        for pattern, config in self.patterns.items():
            if pattern == "visual":
                continue
            false_positive = config.get("false_positive", [])
            if contains_any(line.text, false_positive):
                continue
            grouped_matches = find_keyword_groups(line.text, config)
            ellipsis = [item for item in config.get("ellipsis_patterns", []) if item in line.text]
            if ellipsis:
                grouped_matches.append((clamp_star(int(config.get("star", 3))), ellipsis))
            if not grouped_matches:
                continue
            followup_lines = lines_in_window(
                episode_subtitle.lines,
                start_ms=line.end_ms,
                end_ms=line.end_ms + 5000,
            )
            followup_text = join_text(followup_lines)
            tension = self._followup_tension(followup_text)
            for base_star, matched in grouped_matches:
                star = base_star
                risk_flags: list[str] = []
                if tension == "strong":
                    star += 1
                elif tension == "weak":
                    star -= 1
                    risk_flags.append("followup_weak")
                star = clamp_star(star)
                candidates.append(
                    HookCandidate(
                        id=stable_id("hook", episode_subtitle.episode, pattern, line.index, line.start_ms),
                        episode=episode_subtitle.episode,
                        time_ms=line.start_ms,
                        pattern=pattern,
                        matched_keywords=matched,
                        hook_text=line.text,
                        followup_text=followup_text,
                        followup_tension=tension,
                        star=star,
                        needs_visual_confirm=False,
                        risk_flags=risk_flags,
                    )
                )
        return candidates

    def _detect_visual_hooks(self, episode_subtitle: EpisodeSubtitle) -> list[HookCandidate]:
        config = self.patterns.get("visual")
        if not config:
            return []
        gap_ms = int(config.get("silence_gap_ms", 3000))
        candidates: list[HookCandidate] = []
        lines = episode_subtitle.lines
        for prev_line, next_line in zip(lines, lines[1:]):
            gap = next_line.start_ms - prev_line.end_ms
            if gap < gap_ms:
                continue
            time_ms = prev_line.end_ms + 300
            candidates.append(
                HookCandidate(
                    id=stable_id("hook", episode_subtitle.episode, "visual", prev_line.index, time_ms),
                    episode=episode_subtitle.episode,
                    time_ms=time_ms,
                    pattern="visual",
                    matched_keywords=[f"silence_gap_ms:{gap}"],
                    hook_text=f"Visual gap after: {prev_line.text}",
                    followup_text=next_line.text,
                    followup_tension="unknown",
                    star=clamp_star(int(config.get("star", 4))),
                    needs_visual_confirm=bool(config.get("needs_visual_confirm", True)),
                    risk_flags=["needs_visual_confirm"],
                )
            )
        return candidates

    def _followup_tension(self, text: str) -> str:
        if not text:
            return "unknown"
        if contains_any(text, self.strong_keywords) or "!" in text or "?" in text:
            return "strong"
        if contains_any(text, self.weak_keywords):
            return "weak"
        return "unknown"


def _dedupe_hooks(candidates: list[HookCandidate]) -> list[HookCandidate]:
    best: dict[tuple[int, int, str], HookCandidate] = {}
    for candidate in candidates:
        bucket = (candidate.episode, candidate.time_ms // 1000, candidate.pattern)
        current = best.get(bucket)
        if current is None or candidate.star > current.star:
            best[bucket] = candidate
    return list(best.values())
