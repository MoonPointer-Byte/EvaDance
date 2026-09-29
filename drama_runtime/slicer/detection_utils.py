from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from slicer.models import EpisodeSubtitle, SubtitleLine


def load_yaml(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def load_episode_subtitles(subtitle_dir: Path) -> list[EpisodeSubtitle]:
    episodes: list[EpisodeSubtitle] = []
    for path in sorted(subtitle_dir.glob("ep*/ep*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if "lines" not in data:
            continue
        episodes.append(EpisodeSubtitle(**data))
    return sorted(episodes, key=lambda item: item.episode)


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def find_keywords(text: str, keywords: list[str]) -> list[str]:
    normalized = normalize_text(text)
    return [keyword for keyword in keywords if normalize_text(keyword) in normalized]


def find_keyword_groups(text: str, config: dict) -> list[tuple[int, list[str]]]:
    matches: list[tuple[int, list[str]]] = []
    base_matches = find_keywords(text, config.get("keywords", []))
    if base_matches:
        matches.append((clamp_star(int(config.get("star", 3) or 3)), base_matches))
    groups = config.get("keyword_groups", {})
    if not isinstance(groups, dict):
        return matches
    for raw_star, keywords in groups.items():
        if isinstance(keywords, str):
            keywords = keywords.splitlines()
        if not isinstance(keywords, list):
            continue
        group_matches = find_keywords(text, [str(item) for item in keywords if item])
        if group_matches:
            matches.append((clamp_star(int(raw_star)), group_matches))
    return matches


def contains_any(text: str, phrases: list[str]) -> bool:
    normalized = normalize_text(text)
    return any(normalize_text(phrase) in normalized for phrase in phrases)


def clamp_star(value: int) -> int:
    return max(1, min(5, value))


def lines_in_window(lines: list[SubtitleLine], *, start_ms: int, end_ms: int) -> list[SubtitleLine]:
    return [line for line in lines if line.start_ms >= start_ms and line.start_ms <= end_ms]


def join_text(lines: list[SubtitleLine]) -> str:
    return " ".join(line.text for line in lines).strip()


def stable_id(prefix: str, episode: int, pattern: str, line_index: int, time_ms: int) -> str:
    return f"{prefix}_ep{episode:02d}_{pattern}_{line_index:04d}_{time_ms}"
