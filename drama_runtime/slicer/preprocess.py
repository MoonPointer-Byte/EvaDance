from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml
from pydantic import BaseModel, ConfigDict, Field

from slicer.models import VideoMeta
from slicer.process_control import run_ffmpeg
from slicer.subtitle_gen.video import probe_video
from slicer.tool_paths import with_media_tool_overrides


class PreprocessSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    ffprobe_execution_timeout_sec: float = Field(default=60.0, gt=0)
    ffmpeg_execution_timeout_sec: float = Field(default=1800.0, gt=0)
    media_termination_grace_sec: float = Field(default=10.0, gt=0)
    target_fps: int = Field(default=30, ge=1)
    video_codec: str = "libx264"
    crf: int = Field(default=18, ge=0, le=51)
    preset: str = "slow"
    audio_codec: str = "aac"
    audio_bitrate: str = "160k"
    normalize_audio_loudness: bool = True
    loudnorm_i: float = -16.0
    loudnorm_tp: float = -1.5
    loudnorm_lra: float = 11.0
    target_9x16_width: int = Field(default=720, ge=2)
    target_9x16_height: int = Field(default=1280, ge=2)


@dataclass
class PreprocessResult:
    episode: int
    source_path: Path
    output_path: Path
    source_meta: VideoMeta
    output_meta: VideoMeta
    command: list[str]


def load_preprocess_settings(path: Path = Path("config/settings.yaml")) -> PreprocessSettings:
    if not path.exists():
        return PreprocessSettings(**with_media_tool_overrides({}))
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    shared = data.get("ffmpeg") or {}
    preprocess = data.get("preprocess") or {}
    return PreprocessSettings(**with_media_tool_overrides({**shared, **preprocess}))


def preprocess_batch(
    *,
    videos: list[tuple[int, Path]],
    output_dir: Path,
    settings: PreprocessSettings,
    force: bool = False,
    pause_check: Callable[[], None] | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
) -> list[PreprocessResult]:
    normalized_dir = output_dir / "normalized"
    normalized_dir.mkdir(parents=True, exist_ok=True)
    results: list[PreprocessResult] = []
    total = len(videos)
    if progress_callback:
        progress_callback(0, total)
    for episode, source_path in videos:
        if pause_check:
            pause_check()
        result = preprocess_episode(
            episode=episode,
            source_path=source_path,
            normalized_dir=normalized_dir,
            settings=settings,
            force=force,
        )
        results.append(result)
        _write_json(normalized_dir / f"ep{episode:02d}_meta.json", result.output_meta.model_dump())
        if progress_callback:
            progress_callback(len(results), total)
        if pause_check:
            pause_check()
    _write_json(normalized_dir / "video_meta.json", [result.output_meta.model_dump() for result in results])
    _write_json(
        output_dir / "preprocess_manifest.json",
        [
            {
                "episode": result.episode,
                "source_path": str(result.source_path),
                "output_path": str(result.output_path),
                "source_meta": result.source_meta.model_dump(),
                "output_meta": result.output_meta.model_dump(),
                "command": result.command,
            }
            for result in results
        ],
    )
    return results


def preprocess_episode(
    *,
    episode: int,
    source_path: Path,
    normalized_dir: Path,
    settings: PreprocessSettings,
    force: bool = False,
) -> PreprocessResult:
    source_meta = probe_video(
        source_path,
        episode=episode,
        ffprobe_path=settings.ffprobe_path,
        timeout_sec=settings.ffprobe_execution_timeout_sec,
        termination_grace_sec=settings.media_termination_grace_sec,
    )
    output_path = normalized_dir / f"ep{episode:02d}.mp4"
    final_command = build_ffmpeg_command(
        source_path=source_path,
        output_path=output_path,
        source_meta=source_meta,
        settings=settings,
    )
    if output_path.exists() and not force:
        try:
            output_meta = probe_video(
                output_path,
                episode=episode,
                ffprobe_path=settings.ffprobe_path,
                timeout_sec=settings.ffprobe_execution_timeout_sec,
                termination_grace_sec=settings.media_termination_grace_sec,
            )
            return PreprocessResult(
                episode=episode,
                source_path=source_path,
                output_path=output_path,
                source_meta=source_meta,
                output_meta=output_meta,
                command=final_command,
            )
        except Exception:
            output_path.unlink(missing_ok=True)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path.with_name(f"{output_path.stem}.part{output_path.suffix}")
    temporary_path.unlink(missing_ok=True)
    command = build_ffmpeg_command(
        source_path=source_path,
        output_path=temporary_path,
        source_meta=source_meta,
        settings=settings,
    )
    try:
        run_ffmpeg(
            command,
            timeout_sec=settings.ffmpeg_execution_timeout_sec,
            termination_grace_sec=settings.media_termination_grace_sec,
            operation="preprocess",
            source_path=source_path,
            output_path=temporary_path,
        )
        os.replace(temporary_path, output_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    output_meta = probe_video(
        output_path,
        episode=episode,
        ffprobe_path=settings.ffprobe_path,
        timeout_sec=settings.ffprobe_execution_timeout_sec,
        termination_grace_sec=settings.media_termination_grace_sec,
    )
    return PreprocessResult(
        episode=episode,
        source_path=source_path,
        output_path=output_path,
        source_meta=source_meta,
        output_meta=output_meta,
        command=final_command,
    )


def build_ffmpeg_command(
    *,
    source_path: Path,
    output_path: Path,
    source_meta: VideoMeta,
    settings: PreprocessSettings,
) -> list[str]:
    video_filter = _video_filter(source_meta, settings)
    command = [
        settings.ffmpeg_path,
        "-y",
        "-i",
        str(source_path),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-vf",
        video_filter,
    ]
    if settings.normalize_audio_loudness:
        command.extend(
            [
                "-af",
                f"loudnorm=I={settings.loudnorm_i}:TP={settings.loudnorm_tp}:LRA={settings.loudnorm_lra}",
            ]
        )
    command.extend(
        [
            "-r",
            str(settings.target_fps),
            "-vsync",
            "cfr",
            "-c:v",
            settings.video_codec,
            "-preset",
            settings.preset,
            "-crf",
            str(settings.crf),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            settings.audio_codec,
            "-b:a",
            settings.audio_bitrate,
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    )
    return command


def _video_filter(source_meta: VideoMeta, settings: PreprocessSettings) -> str:
    fps = f"fps={settings.target_fps}"
    if source_meta.aspect == "9:16":
        width = settings.target_9x16_width
        height = settings.target_9x16_height
        return (
            f"{fps},"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
            "setsar=1"
        )
    return f"{fps},scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1"


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
