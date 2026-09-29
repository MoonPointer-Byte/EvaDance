from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml
from pydantic import BaseModel, ConfigDict, Field

from slicer.episode_discovery import episode_from_name
from slicer.models import PosterFrameSegment


class PosterFrameSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    scan_ms: int = Field(default=3000, ge=500)
    sample_fps: int = Field(default=10, ge=1)
    resize_width: int = Field(default=160, ge=16)
    static_diff_threshold: float = Field(default=2.5, ge=0)
    jump_diff_threshold: float = Field(default=8.0, ge=0)
    min_static_ms: int = Field(default=500, ge=0)
    max_poster_ms: int = Field(default=3000, ge=500)
    single_frame_poster: bool = True
    ocr_verify: bool = True
    title_keywords: list[str] = Field(default_factory=list)
    title_min_keyword_matches: int = Field(default=2, ge=1)


@dataclass
class PosterStageResult:
    segments: list[PosterFrameSegment]
    output_dir: Path


def load_poster_frame_settings(path: Path = Path("config/settings.yaml")) -> PosterFrameSettings:
    if not path.exists():
        return PosterFrameSettings()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return PosterFrameSettings(**(data.get("poster_frame") or {}))


def run_poster_frame_stage(
    *,
    video_dir: Path,
    output_dir: Path,
    settings: PosterFrameSettings,
    pause_check: Callable[[], None] | None = None,
) -> PosterStageResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    samples_dir = output_dir / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    segments: list[PosterFrameSegment] = []
    for video_path in sorted(video_dir.glob("ep*.mp4")):
        if pause_check:
            pause_check()
        episode = episode_from_name(video_path.name)
        if episode is None:
            continue
        segment = detect_poster_frame_segment(
            episode=episode,
            video_path=video_path,
            settings=settings,
            samples_dir=samples_dir,
            pause_check=pause_check,
        )
        segments.append(segment)
        if pause_check:
            pause_check()
    _write_json(output_dir / "poster_segments.json", [item.model_dump() for item in segments])
    _write_summary(output_dir / "poster_summary.md", segments)
    return PosterStageResult(segments=segments, output_dir=output_dir)


def detect_poster_frame_segment(
    *,
    episode: int,
    video_path: Path,
    settings: PosterFrameSettings,
    samples_dir: Path,
    pause_check: Callable[[], None] | None = None,
) -> PosterFrameSegment:
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("OpenCV is required for poster frame detection") from exc

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {video_path}")

    sample_step_ms = max(1, int(round(1000 / settings.sample_fps)))
    samples: list[tuple[int, object]] = []
    t_ms = 0
    try:
        while t_ms <= settings.scan_ms:
            if pause_check:
                pause_check()
            cap.set(cv2.CAP_PROP_POS_MSEC, t_ms)
            ok, frame = cap.read()
            if not ok:
                break
            samples.append((t_ms, _prepare_frame(frame, settings.resize_width, cv2, np)))
            t_ms += sample_step_ms
    finally:
        cap.release()

    risk_flags: list[str] = []
    if len(samples) < 2:
        return _empty_segment(episode, "insufficient_frames")

    diffs: list[tuple[int, float]] = []
    for (time_ms, frame), (_, previous) in zip(samples[1:], samples[:-1]):
        diffs.append((time_ms, float(np.mean(np.abs(frame.astype("float32") - previous.astype("float32"))))))

    static_diffs: list[float] = []
    break_time_ms = 0
    jump_diff = 0.0
    for time_ms, diff in diffs:
        if diff <= settings.static_diff_threshold:
            static_diffs.append(diff)
            break_time_ms = time_ms
            continue
        jump_diff = diff
        break_time_ms = time_ms
        break

    if jump_diff >= settings.jump_diff_threshold:
        break_time_ms = _refine_first_jump_ms(
            video_path=video_path,
            reference_frame=samples[0][1],
            upper_bound_ms=break_time_ms,
            settings=settings,
            cv2=cv2,
            np=np,
            pause_check=pause_check,
        )

    static_duration_ms = min(break_time_ms, settings.max_poster_ms)
    avg_static_diff = sum(static_diffs) / len(static_diffs) if static_diffs else 0.0

    duration_candidate = (
        static_duration_ms >= settings.min_static_ms
        and jump_diff >= settings.jump_diff_threshold
    )

    sample_path: Path | None = None
    ocr_text = ""
    title_match = False
    should_ocr = settings.ocr_verify and (
        duration_candidate
        or (
            settings.single_frame_poster
            and 0 < static_duration_ms < settings.min_static_ms
            and jump_diff >= settings.jump_diff_threshold
        )
    )
    if should_ocr:
        sample_ms = 0 if static_duration_ms < settings.min_static_ms else static_duration_ms // 2
        sample_path = _write_sample_frame(video_path, samples_dir, episode, sample_ms)
        ocr_text = _ocr_image(sample_path)
        title_match = _title_matches(
            ocr_text,
            settings.title_keywords,
            settings.title_min_keyword_matches,
        )

    single_frame_candidate = (
        settings.single_frame_poster
        and 0 < static_duration_ms < settings.min_static_ms
        and jump_diff >= settings.jump_diff_threshold
        and title_match
    )
    should_skip = duration_candidate or single_frame_candidate

    if sample_path is None and should_skip:
        sample_path = _write_sample_frame(video_path, samples_dir, episode, static_duration_ms // 2)

    if single_frame_candidate:
        risk_flags.append("ultra_short_title_card")

    if settings.ocr_verify and sample_path is not None:
        if settings.title_keywords and not title_match:
            risk_flags.append("title_ocr_not_matched")
        if not ocr_text:
            risk_flags.append("title_ocr_empty")

    if not should_skip:
        if static_duration_ms < settings.min_static_ms:
            risk_flags.append("static_segment_too_short")
        if jump_diff < settings.jump_diff_threshold:
            risk_flags.append("no_clear_jump_after_static_segment")

    confidence = _confidence(
        should_skip=should_skip,
        static_duration_ms=static_duration_ms,
        avg_static_diff=avg_static_diff,
        jump_diff=jump_diff,
        settings=settings,
        title_match=title_match,
    )
    return PosterFrameSegment(
        episode=episode,
        start_ms=0,
        end_ms=static_duration_ms if should_skip else 0,
        should_skip=should_skip,
        static_duration_ms=static_duration_ms,
        avg_static_diff=round(avg_static_diff, 4),
        jump_diff=round(jump_diff, 4),
        confidence=round(confidence, 4),
        ocr_text=ocr_text,
        title_match=title_match,
        sample_path=str(sample_path) if sample_path else None,
        risk_flags=risk_flags,
    )


def _prepare_frame(frame, resize_width: int, cv2, np):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    height, width = gray.shape[:2]
    resize_height = max(1, int(height * (resize_width / width)))
    small = cv2.resize(gray, (resize_width, resize_height), interpolation=cv2.INTER_AREA)
    return small.astype(np.uint8)


def _refine_first_jump_ms(
    *,
    video_path: Path,
    reference_frame,
    upper_bound_ms: int,
    settings: PosterFrameSettings,
    cv2,
    np,
    pause_check: Callable[[], None] | None = None,
) -> int:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return upper_bound_ms

    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    frame_duration_ms = max(1, int(round(1000 / fps)))
    max_frames = max(1, int(round(upper_bound_ms / frame_duration_ms)) + 1)
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    ok, _frame = cap.read()
    if not ok:
        cap.release()
        return upper_bound_ms

    refined_ms = upper_bound_ms
    try:
        for frame_index in range(1, max_frames + 1):
            if pause_check:
                pause_check()
            ok, frame = cap.read()
            if not ok:
                break
            prepared = _prepare_frame(frame, settings.resize_width, cv2, np)
            diff = float(np.mean(np.abs(prepared.astype("float32") - reference_frame.astype("float32"))))
            if diff >= settings.jump_diff_threshold:
                refined_ms = max(frame_duration_ms, min(int(round(frame_index * 1000 / fps)), upper_bound_ms))
                break
    finally:
        cap.release()
    return refined_ms


def _write_sample_frame(video_path: Path, samples_dir: Path, episode: int, sample_ms: int) -> Path:
    import cv2

    cap = cv2.VideoCapture(str(video_path))
    cap.set(cv2.CAP_PROP_POS_MSEC, sample_ms)
    ok, frame = cap.read()
    cap.release()
    output_path = samples_dir / f"ep{episode:02d}_poster_sample.png"
    if ok:
        cv2.imwrite(str(output_path), frame)
    return output_path


def _ocr_image(image_path: Path) -> str:
    try:
        from slicer.subtitle_gen.ocr import PaddleOCRRunner, RetryableOCRError

        text, _confidence = _get_ocr_runner().recognize(image_path)
        return text
    except RetryableOCRError:
        raise
    except Exception:
        return ""


def _get_ocr_runner():
    from slicer.subtitle_gen.ocr import PaddleOCRRunner

    if not hasattr(_get_ocr_runner, "_runner"):
        _get_ocr_runner._runner = PaddleOCRRunner(lang="en")  # type: ignore[attr-defined]
    return _get_ocr_runner._runner  # type: ignore[attr-defined]


def _title_matches(ocr_text: str, title_keywords: list[str], min_matches: int) -> bool:
    if not title_keywords:
        return False
    normalized = _normalize_title_text(ocr_text)
    matches = sum(1 for keyword in title_keywords if _normalize_title_text(keyword) in normalized)
    return matches >= min(min_matches, len(title_keywords))


def _normalize_title_text(value: str) -> str:
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _confidence(
    *,
    should_skip: bool,
    static_duration_ms: int,
    avg_static_diff: float,
    jump_diff: float,
    settings: PosterFrameSettings,
    title_match: bool,
) -> float:
    if not should_skip:
        return 0.0
    duration_score = min(1.0, static_duration_ms / max(1, settings.min_static_ms * 2))
    static_score = max(0.0, 1.0 - (avg_static_diff / max(0.1, settings.static_diff_threshold)))
    jump_score = min(1.0, jump_diff / max(0.1, settings.jump_diff_threshold * 2))
    title_bonus = 0.15 if title_match else 0.0
    return min(1.0, duration_score * 0.35 + static_score * 0.35 + jump_score * 0.3 + title_bonus)


def _empty_segment(episode: int, risk: str) -> PosterFrameSegment:
    return PosterFrameSegment(
        episode=episode,
        start_ms=0,
        end_ms=0,
        should_skip=False,
        static_duration_ms=0,
        avg_static_diff=0.0,
        jump_diff=0.0,
        confidence=0.0,
        ocr_text="",
        title_match=False,
        sample_path=None,
        risk_flags=[risk],
    )


def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_summary(path: Path, segments: list[PosterFrameSegment]) -> None:
    lines = [
        "# Poster Frame Summary",
        "",
        f"- Episodes scanned: {len(segments)}",
        f"- Poster segments detected: {sum(1 for item in segments if item.should_skip)}",
        "",
        "| Episode | Skip | Start | End | Static ms | Avg diff | Jump diff | Confidence | OCR title | Risk |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for item in sorted(segments, key=lambda segment: segment.episode):
        lines.append(
            f"| {item.episode:02d} | {item.should_skip} | {item.start_ms / 1000:.2f}s | "
            f"{item.end_ms / 1000:.2f}s | {item.static_duration_ms} | {item.avg_static_diff:.2f} | "
            f"{item.jump_diff:.2f} | {item.confidence:.2f} | {item.ocr_text[:40]} | "
            f"{', '.join(item.risk_flags)} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
