from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from slicer.models import VideoMeta
from slicer.process_control import run_ffmpeg


def _aspect(width: int, height: int) -> str:
    ratio = width / height
    candidates = {
        "9:16": 9 / 16,
        "16:9": 16 / 9,
        "3:4": 3 / 4,
    }
    for name, target in candidates.items():
        if abs(ratio - target) < 0.03:
            return name
    return "other"


def probe_video(path: Path, *, episode: int, ffprobe_path: str = "ffprobe") -> VideoMeta:
    try:
        proc = subprocess.run(
            [
                ffprobe_path,
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate",
                "-of",
                "json",
                str(path),
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
        )
    except FileNotFoundError:
        fallback = _ffmpeg_probe_fallback()
        if fallback is None:
            raise
        return _probe_video_with_ffmpeg(path, episode=episode, ffmpeg_path=fallback)

    data = json.loads(proc.stdout)
    video_stream = next(stream for stream in data["streams"] if stream.get("codec_type") == "video")
    duration_ms = int(round(float(data["format"]["duration"]) * 1000))
    fps = float(Fraction(video_stream.get("r_frame_rate", "0/1")))
    width = int(video_stream["width"])
    height = int(video_stream["height"])
    return VideoMeta(
        episode=episode,
        path=str(path),
        duration_ms=duration_ms,
        width=width,
        height=height,
        fps=fps,
        aspect=_aspect(width, height),
    )


def _ffmpeg_probe_fallback() -> str | None:
    ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path:
        return ffmpeg_path
    try:
        import imageio_ffmpeg
    except Exception:
        return None
    return imageio_ffmpeg.get_ffmpeg_exe()


def _probe_video_with_ffmpeg(path: Path, *, episode: int, ffmpeg_path: str) -> VideoMeta:
    proc = subprocess.run(
        [ffmpeg_path, "-hide_banner", "-i", str(path)],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    info = f"{proc.stdout}\n{proc.stderr}"
    duration_ms = _parse_ffmpeg_duration_ms(info)
    width, height, fps = _parse_ffmpeg_video_stream(info)
    return VideoMeta(
        episode=episode,
        path=str(path),
        duration_ms=duration_ms,
        width=width,
        height=height,
        fps=fps,
        aspect=_aspect(width, height),
    )


def _parse_ffmpeg_duration_ms(info: str) -> int:
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if not match:
        raise RuntimeError("Could not parse video duration from ffmpeg output")
    hours = int(match.group(1))
    minutes = int(match.group(2))
    seconds = float(match.group(3))
    return int(round(((hours * 60 + minutes) * 60 + seconds) * 1000))


def _parse_ffmpeg_video_stream(info: str) -> tuple[int, int, float]:
    line = next((item for item in info.splitlines() if " Video: " in item), "")
    if not line:
        raise RuntimeError("Could not find video stream in ffmpeg output")

    size_match = None
    for candidate in re.finditer(r"(?<![\d.])(\d{2,5})x(\d{2,5})(?![\d.])", line):
        width = int(candidate.group(1))
        height = int(candidate.group(2))
        if 100 <= width <= 10000 and 100 <= height <= 10000:
            size_match = candidate
            break
    if size_match is None:
        raise RuntimeError("Could not parse video dimensions from ffmpeg output")

    fps_match = re.search(r"(\d+(?:\.\d+)?)\s*fps", line) or re.search(r"(\d+(?:\.\d+)?)\s*tbr", line)
    fps = float(fps_match.group(1)) if fps_match else 0.0
    return int(size_match.group(1)), int(size_match.group(2)), fps


def extract_audio_16k(video_path: Path, audio_path: Path, *, ffmpeg_path: str = "ffmpeg") -> None:
    audio_path.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            ffmpeg_path,
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(audio_path),
        ],
    )
