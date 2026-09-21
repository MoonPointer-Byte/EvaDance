from __future__ import annotations

from pathlib import Path

from slicer.detection_utils import clamp_star, contains_any, find_keyword_groups, load_yaml, stable_id
from slicer.models import BreakpointCandidate, EpisodeSubtitle, SubtitleLine


class BreakpointDetector:
    def __init__(self, rules_path: Path) -> None:
        self.rules = load_yaml(rules_path)
        self.patterns = self.rules.get("patterns", {})
        self.false_positive = self.rules.get("false_positive", [])

    def detect_episode(self, episode_subtitle: EpisodeSubtitle) -> list[BreakpointCandidate]:
        candidates: list[BreakpointCandidate] = []
        lines = episode_subtitle.lines
        for index, line in enumerate(lines):
            candidates.extend(self._detect_line(episode_subtitle, line, _next_line(lines, index)))
        return sorted(_dedupe_breakpoints(candidates), key=lambda item: (-item.star, item.episode, item.time_ms))

    def _detect_line(
        self,
        episode_subtitle: EpisodeSubtitle,
        line: SubtitleLine,
        next_line: SubtitleLine | None,
    ) -> list[BreakpointCandidate]:
        if contains_any(line.text, self.false_positive):
            return []
        candidates: list[BreakpointCandidate] = []
        for pattern, config in self.patterns.items():
            grouped_matches = find_keyword_groups(line.text, config)
            if not grouped_matches:
                continue
            time_ms = line.end_ms + 300
            risk_flags: list[str] = []
            if next_line and time_ms >= next_line.start_ms:
                time_ms = max(line.end_ms, next_line.start_ms - 100)
                risk_flags.append("tight_next_dialogue")
            if line.end_ms - line.start_ms < 800:
                risk_flags.append("very_short_line")
            for star, matched in grouped_matches:
                candidates.append(
                    BreakpointCandidate(
                        id=stable_id("bp", episode_subtitle.episode, pattern, line.index, time_ms),
                        episode=episode_subtitle.episode,
                        time_ms=time_ms,
                        pattern=pattern,
                        matched_keywords=matched,
                        breakpoint_text=line.text,
                        star=star,
                        risk_flags=risk_flags,
                    )
                )
        return candidates


def _next_line(lines: list[SubtitleLine], index: int) -> SubtitleLine | None:
    next_index = index + 1
    if next_index >= len(lines):
        return None
    return lines[next_index]


def _dedupe_breakpoints(candidates: list[BreakpointCandidate]) -> list[BreakpointCandidate]:
    best: dict[tuple[int, int, str], BreakpointCandidate] = {}
    for candidate in candidates:
        bucket = (candidate.episode, candidate.time_ms // 1000, candidate.pattern)
        current = best.get(bucket)
        if current is None or candidate.star > current.star:
            best[bucket] = candidate
    return list(best.values())
