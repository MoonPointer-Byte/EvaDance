from __future__ import annotations

import os
from typing import Any


def with_media_tool_overrides(values: dict[str, Any]) -> dict[str, Any]:
    """Apply deployment-only executable overrides without mutating config files."""
    resolved = dict(values)
    if os.getenv("DRAMA_FFMPEG_PATH"):
        resolved["ffmpeg_path"] = os.environ["DRAMA_FFMPEG_PATH"]
    if os.getenv("DRAMA_FFPROBE_PATH"):
        resolved["ffprobe_path"] = os.environ["DRAMA_FFPROBE_PATH"]
    return resolved
