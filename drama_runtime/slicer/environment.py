from __future__ import annotations

import importlib.util
from pathlib import Path
import shutil
from dataclasses import dataclass

from slicer.process_control import run_ffmpeg


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


def _module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def check_ffmpeg(ffmpeg_path: str = "ffmpeg", ffprobe_path: str = "ffprobe") -> list[CheckResult]:
    results: list[CheckResult] = []
    for name, path in (("ffmpeg", ffmpeg_path), ("ffprobe", ffprobe_path)):
        found = shutil.which(path)
        if found is None and Path(path).exists():
            found = str(Path(path))
        results.append(CheckResult(name=name, ok=bool(found), detail=found or f"{path} not found"))

    try:
        proc = run_ffmpeg(
            [ffmpeg_path, "-hide_banner", "-filters"],
            timeout_sec=10,
            termination_grace_sec=2,
            operation="ffmpeg_environment_check",
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        has_libass = " ass " in combined and " subtitles " in combined
        detail = "libass filters available" if has_libass else "libass filters missing"
        results.append(CheckResult(name="ffmpeg_libass", ok=has_libass, detail=detail))
    except Exception as exc:
        results.append(CheckResult(name="ffmpeg_libass", ok=False, detail=str(exc)))
    return results


def check_python_packages() -> list[CheckResult]:
    packages = [
        ("pydantic", "pydantic"),
        ("yaml", "PyYAML"),
        ("rapidfuzz", "rapidfuzz"),
        ("PIL", "Pillow"),
        ("faster_whisper", "faster-whisper"),
        ("paddleocr", "PaddleOCR"),
        ("paddle", "paddlepaddle"),
        ("cv2", "OpenCV"),
    ]
    return [
        CheckResult(name=display, ok=_module_available(module), detail="installed" if _module_available(module) else "missing")
        for module, display in packages
    ]
