from __future__ import annotations

import re
from pathlib import Path


def is_sidecar_file(path: Path) -> bool:
    return path.name.startswith("._")


def episode_from_name(name: str) -> int | None:
    stem = Path(name).stem.strip()
    if re.fullmatch(r"\d{1,4}", stem):
        return int(stem)
    patterns = [
        r"(?:^|[-_\s])(?:ep?)?0*(\d{1,4})(?:\D|$)",
        r"-(\d{1,4})(?:_|\.)",
    ]
    for pattern in patterns:
        match = re.search(pattern, name, re.IGNORECASE)
        if match:
            return int(match.group(1))
    return None


def parse_episode_selector(value: str | None) -> set[int] | None:
    if not value:
        return None
    episodes: set[int] = set()
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            left, right = part.split("-", 1)
            episodes.update(range(int(left), int(right) + 1))
        else:
            episodes.add(int(part))
    return episodes


def collect_episode_videos(
    *,
    input_folder: Path,
    episodes: set[int] | None = None,
    include_trimmed: bool = False,
) -> list[tuple[int, Path]]:
    items_by_episode: dict[int, Path] = {}
    for path in input_folder.glob("*.mp4"):
        if is_sidecar_file(path):
            continue
        if not include_trimmed and "trimmed" in path.stem.lower():
            continue
        episode = episode_from_name(path.name)
        if episode is None:
            continue
        if episodes and episode not in episodes:
            continue
        current = items_by_episode.get(episode)
        if current is None or _episode_file_priority(path) > _episode_file_priority(current):
            items_by_episode[episode] = path
    return sorted(items_by_episode.items(), key=lambda item: item[0])


def _episode_file_priority(path: Path) -> tuple[int, int, str]:
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    numeric_name = int(path.stem.isdigit())
    return (size, numeric_name, path.name)
