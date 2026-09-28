from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any


def with_media_tool_overrides(values: dict[str, Any]) -> dict[str, Any]:
    """Resolve media executables across legacy and integrated deployments.

    Older drama configurations pointed at ``work/bin/*``.  That directory is
    not part of the EVA deployment, so a stale configured path must not prevent
    discovery of a system/Homebrew installation.
    """
    resolved = dict(values)
    resolved["ffmpeg_path"] = _resolve_tool(
        configured=resolved.get("ffmpeg_path"),
        environment_name="DRAMA_FFMPEG_PATH",
        executable_name="ffmpeg",
    )
    resolved["ffprobe_path"] = _resolve_tool(
        configured=resolved.get("ffprobe_path"),
        environment_name="DRAMA_FFPROBE_PATH",
        executable_name="ffprobe",
    )
    return resolved


def _resolve_tool(*, configured: Any, environment_name: str, executable_name: str) -> str:
    explicit = os.getenv(environment_name)
    if explicit and explicit.strip():
        return str(Path(explicit.strip()).expanduser())

    configured_value = str(configured or executable_name).strip()
    configured_match = _find_executable(configured_value)
    if configured_match:
        return configured_match

    # GUI/watchdog processes on macOS often do not inherit Homebrew's PATH.
    # Check the normal system locations explicitly after PATH lookup.
    discovered = shutil.which(executable_name)
    if discovered:
        return discovered
    for directory in (Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin")):
        candidate = directory / executable_name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)

    # Preserve the configured value so the caller's self-check/error still
    # identifies the exact missing executable when no installation exists.
    return configured_value


def _find_executable(value: str) -> str | None:
    candidate = Path(value).expanduser()
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate.resolve())
    if candidate.parent == Path("."):
        return shutil.which(value)
    return None
