from __future__ import annotations

from pathlib import Path

from slicer import tool_paths


def test_media_tool_environment_override_has_priority(monkeypatch, tmp_path: Path) -> None:
    explicit = tmp_path / "custom ffmpeg"
    monkeypatch.setenv("DRAMA_FFMPEG_PATH", str(explicit))
    monkeypatch.setattr(tool_paths.shutil, "which", lambda _name: "/usr/bin/ffmpeg")

    resolved = tool_paths.with_media_tool_overrides({"ffmpeg_path": "work/bin/ffmpeg"})

    assert resolved["ffmpeg_path"] == str(explicit)


def test_stale_legacy_path_falls_back_to_path_lookup(monkeypatch) -> None:
    monkeypatch.delenv("DRAMA_FFMPEG_PATH", raising=False)
    monkeypatch.delenv("DRAMA_FFPROBE_PATH", raising=False)
    discovered = {
        "ffmpeg": "/opt/homebrew/bin/ffmpeg",
        "ffprobe": "/opt/homebrew/bin/ffprobe",
    }
    monkeypatch.setattr(tool_paths.shutil, "which", discovered.get)

    resolved = tool_paths.with_media_tool_overrides(
        {"ffmpeg_path": "work/bin/ffmpeg", "ffprobe_path": "work/bin/ffprobe"}
    )

    assert resolved == {
        "ffmpeg_path": "/opt/homebrew/bin/ffmpeg",
        "ffprobe_path": "/opt/homebrew/bin/ffprobe",
    }


def test_existing_configured_executable_is_preserved(monkeypatch, tmp_path: Path) -> None:
    executable = tmp_path / "ffmpeg"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.delenv("DRAMA_FFMPEG_PATH", raising=False)

    resolved = tool_paths.with_media_tool_overrides({"ffmpeg_path": str(executable)})

    assert resolved["ffmpeg_path"] == str(executable.resolve())
