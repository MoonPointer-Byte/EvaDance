from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageFilter, ImageOps

from slicer.models import SubtitleLine, VideoMeta
from slicer.process_control import run_ffmpeg
from slicer.subtitle_gen.ocr_process import (
    DEFAULT_OCR_EXECUTION_TIMEOUT_SEC,
    DEFAULT_OCR_QUEUE_TIMEOUT_SEC,
    OCRError,
    OCRExecutionTimeout,
    OCRProcessCrashed,
    OCRQueueTimeout,
    RetryableOCRError,
    get_ocr_process_service,
)
from slicer.subtitle_gen.settings import SubtitleGenSettings
from slicer.subtitle_gen.srt_utils import reindex_lines


try:
    from rapidfuzz import fuzz
except ImportError:  # pragma: no cover
    fuzz = None


@dataclass
class OCRCue:
    index: int
    start_ms: int
    end_ms: int
    sample_ms: int
    asr_text: str
    ocr_text: str
    confidence: float
    crop_path: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass
class TimingRefinement:
    index: int
    old_start_ms: int
    old_end_ms: int
    new_start_ms: int
    new_end_ms: int
    matched_samples: list[dict[str, object]]
    reason: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _roi_ratio(roi: str) -> float:
    match = re.fullmatch(r"bottom_(\d+)", roi)
    if match:
        return max(0.05, min(0.8, int(match.group(1)) / 100))
    return 0.2


def _clean_ocr_text(value: str) -> str:
    value = value.replace("|", "I")
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"\s+([,.?!:;])", r"\1", value)
    return value.strip()


def _for_compare(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _text_similarity(left: str, right: str) -> float:
    left_norm = _for_compare(left)
    right_norm = _for_compare(right)
    if not left_norm or not right_norm:
        return 0.0
    if fuzz is not None:
        return fuzz.token_set_ratio(left_norm, right_norm) / 100
    return SequenceMatcher(None, left_norm, right_norm).ratio()


def _has_letters(text: str) -> bool:
    return sum(ch.isalpha() for ch in text) >= 2


class _NativePaddleOCRRunner:
    def __init__(self, *, lang: str) -> None:
        try:
            from paddleocr import PaddleOCR
        except ImportError as exc:
            raise OCRError("PaddleOCR is not installed") from exc

        attempts = [
            {
                "lang": lang,
                "use_doc_orientation_classify": False,
                "use_doc_unwarping": False,
                "use_textline_orientation": False,
            },
            {"lang": lang, "use_angle_cls": False, "show_log": False},
            {"lang": lang},
        ]
        last_error: Exception | None = None
        for kwargs in attempts:
            try:
                self._ocr = PaddleOCR(**kwargs)
                self._accepts_cls_arg = True
                return
            except Exception as exc:  # PaddleOCR has version-specific kwargs.
                last_error = exc
        raise OCRError(f"Could not initialize PaddleOCR: {last_error}")

    def recognize(self, image_path: Path) -> tuple[str, float]:
        if hasattr(self._ocr, "ocr"):
            if self._accepts_cls_arg:
                try:
                    result = self._ocr.ocr(str(image_path), cls=True)
                except TypeError:
                    self._accepts_cls_arg = False
                    result = self._ocr.ocr(str(image_path))
            else:
                result = self._ocr.ocr(str(image_path))
        elif hasattr(self._ocr, "predict"):
            result = self._ocr.predict(input=str(image_path))
        else:
            raise OCRError("Unknown PaddleOCR API")
        texts, scores = _extract_paddle_result(result)
        if not texts:
            return "", 0.0
        return _clean_ocr_text(" ".join(texts)), sum(scores) / max(1, len(scores))


class PaddleOCRRunner:
    """Compatibility proxy; Paddle native code only runs in the OCR subprocess."""

    def __init__(
        self,
        *,
        lang: str,
        execution_timeout_sec: float = DEFAULT_OCR_EXECUTION_TIMEOUT_SEC,
        queue_timeout_sec: float | None = DEFAULT_OCR_QUEUE_TIMEOUT_SEC,
    ) -> None:
        self.lang = lang
        self.execution_timeout_sec = execution_timeout_sec
        self.queue_timeout_sec = queue_timeout_sec

    def recognize(self, image_path: Path) -> tuple[str, float]:
        return get_ocr_process_service().recognize(
            lang=self.lang,
            image_path=image_path,
            execution_timeout_sec=self.execution_timeout_sec,
            queue_timeout_sec=self.queue_timeout_sec,
        )


@lru_cache(maxsize=8)
def _shared_ocr_runner(
    lang: str,
    execution_timeout_sec: float = DEFAULT_OCR_EXECUTION_TIMEOUT_SEC,
    queue_timeout_sec: float | None = DEFAULT_OCR_QUEUE_TIMEOUT_SEC,
) -> PaddleOCRRunner:
    """Reuse a lightweight proxy; the isolated process owns and reuses model weights."""
    runner = PaddleOCRRunner(lang=lang)
    # Attribute assignment keeps the long-standing ``PaddleOCRRunner(lang=...)``
    # constructor contract used by integrations and tests.
    if hasattr(runner, "execution_timeout_sec"):
        runner.execution_timeout_sec = execution_timeout_sec
    if hasattr(runner, "queue_timeout_sec"):
        runner.queue_timeout_sec = queue_timeout_sec
    return runner


def _recognize(runner: PaddleOCRRunner, image_path: Path) -> tuple[str, float]:
    return runner.recognize(image_path)


def _extract_paddle_result(result: Any) -> tuple[list[str], list[float]]:
    texts: list[str] = []
    scores: list[float] = []

    def add(text: Any, score: Any = None) -> None:
        if text is None:
            return
        clean = str(text).strip()
        if not clean:
            return
        texts.append(clean)
        try:
            scores.append(float(score))
        except (TypeError, ValueError):
            scores.append(0.0)

    def walk(node: Any) -> None:
        if node is None:
            return
        if isinstance(node, dict):
            rec_texts = node.get("rec_texts")
            rec_scores = node.get("rec_scores") or []
            if isinstance(rec_texts, list):
                for i, text in enumerate(rec_texts):
                    score = rec_scores[i] if i < len(rec_scores) else None
                    add(text, score)
                return
            text = node.get("text") or node.get("rec_text")
            score = node.get("score") or node.get("rec_score")
            if text:
                add(text, score)
                return
            for value in node.values():
                walk(value)
            return
        if hasattr(node, "get"):
            try:
                walk(dict(node))
                return
            except Exception:
                pass
        if isinstance(node, (list, tuple)):
            if len(node) == 2 and isinstance(node[1], (list, tuple)) and len(node[1]) >= 2:
                add(node[1][0], node[1][1])
                return
            for item in node:
                walk(item)

    walk(result)
    return texts, scores


def _is_non_dialogue_caption(text: str) -> bool:
    clean = text.strip().lower()
    if not clean:
        return True
    if "♪" in clean:
        return True
    bracketed = clean.startswith("[") and clean.endswith("]")
    starred = clean.startswith("*") and clean.endswith("*")
    if bracketed or starred:
        return any(token in clean for token in ("music", "song", "sound", "sfx", "applause"))
    return False


def _extract_frame(
    video_path: Path,
    output_path: Path,
    sample_ms: int,
    *,
    ffmpeg_path: str,
    timeout_sec: float = 900.0,
    termination_grace_sec: float = 10.0,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            ffmpeg_path,
            "-v",
            "error",
            "-y",
            "-ss",
            f"{sample_ms / 1000:.3f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            str(output_path),
        ],
        timeout_sec=timeout_sec,
        termination_grace_sec=termination_grace_sec,
        operation="ocr_frame_extract",
        source_path=video_path,
        output_path=output_path,
    )


def _crop_and_preprocess(
    frame_path: Path,
    crop_path: Path,
    *,
    meta: VideoMeta,
    settings: SubtitleGenSettings,
) -> None:
    image = Image.open(frame_path).convert("RGB")
    width, height = image.size
    ratio = _roi_ratio(settings.subtitle_roi)
    y0 = int(height * (1 - ratio))
    crop = image.crop((0, y0, width, height))
    if settings.ocr_preprocess:
        crop = ImageOps.grayscale(crop)
        crop = ImageOps.autocontrast(crop)
        crop = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.LANCZOS)
        crop = crop.filter(ImageFilter.UnsharpMask(radius=1, percent=160, threshold=3))
        crop = crop.convert("RGB")
    crop_path.parent.mkdir(parents=True, exist_ok=True)
    crop.save(crop_path)


def run_ocr_for_lines(
    *,
    video_path: Path,
    lines: list[SubtitleLine],
    meta: VideoMeta,
    settings: SubtitleGenSettings,
    work_dir: Path,
    pause_check: Callable[[], None] | None = None,
) -> list[OCRCue]:
    runner = _shared_ocr_runner(
        settings.ocr_lang,
        settings.ocr_execution_timeout_sec,
        settings.ocr_queue_timeout_sec,
    )
    frame_dir = work_dir / "ocr_frames"
    crop_dir = work_dir / "ocr_crops"
    records: list[OCRCue] = []
    processed = 0
    for offset, line in enumerate(lines):
        if pause_check:
            pause_check()
        selected = offset % settings.ocr_every_n == 0
        if settings.ocr_max_lines is not None and processed >= settings.ocr_max_lines:
            selected = False
        sample_ms = min(max(line.start_ms + 120, (line.start_ms + line.end_ms) // 2), meta.duration_ms)
        if not selected:
            records.append(
                OCRCue(
                    index=line.index,
                    start_ms=line.start_ms,
                    end_ms=line.end_ms,
                    sample_ms=sample_ms,
                    asr_text=line.text,
                    ocr_text="",
                    confidence=0.0,
                    crop_path=None,
                    error="not_sampled",
                )
            )
            continue
        processed += 1
        frame_path = frame_dir / f"{line.index:04d}.png"
        crop_path = crop_dir / f"{line.index:04d}.png"
        try:
            _extract_frame(
                video_path,
                frame_path,
                sample_ms,
                ffmpeg_path=settings.ffmpeg_path,
                timeout_sec=settings.lightweight_ffmpeg_execution_timeout_sec,
                termination_grace_sec=settings.media_termination_grace_sec,
            )
            _crop_and_preprocess(frame_path, crop_path, meta=meta, settings=settings)
            text, confidence = _recognize(runner, crop_path)
            records.append(
                OCRCue(
                    index=line.index,
                    start_ms=line.start_ms,
                    end_ms=line.end_ms,
                    sample_ms=sample_ms,
                    asr_text=line.text,
                    ocr_text=text,
                    confidence=confidence,
                    crop_path=str(crop_path),
                )
            )
        except RetryableOCRError:
            raise
        except Exception as exc:
            records.append(
                OCRCue(
                    index=line.index,
                    start_ms=line.start_ms,
                    end_ms=line.end_ms,
                    sample_ms=sample_ms,
                    asr_text=line.text,
                    ocr_text="",
                    confidence=0.0,
                    crop_path=str(crop_path),
                    error=str(exc),
                )
            )
        if pause_check:
            pause_check()
    return records


def refine_timings_with_ocr(
    *,
    video_path: Path,
    lines: list[SubtitleLine],
    meta: VideoMeta,
    settings: SubtitleGenSettings,
    work_dir: Path,
    pause_check: Callable[[], None] | None = None,
) -> tuple[list[SubtitleLine], list[TimingRefinement]]:
    if not settings.ocr_refine_timing:
        return lines, []
    candidates = [
        line
        for line in lines
        if not _is_non_dialogue_caption(line.text)
        and (line.end_ms - line.start_ms >= settings.ocr_refine_min_duration_ms or line.start_ms <= 250)
    ]
    if not candidates:
        return lines, []

    runner = _shared_ocr_runner(
        settings.ocr_lang,
        settings.ocr_execution_timeout_sec,
        settings.ocr_queue_timeout_sec,
    )
    frame_dir = work_dir / "ocr_timing_frames"
    crop_dir = work_dir / "ocr_timing_crops"
    by_index = {line.index: line for line in lines}
    refinements: list[TimingRefinement] = []

    for line in candidates:
        if pause_check:
            pause_check()
        scan_start = max(0, line.start_ms)
        scan_end = min(meta.duration_ms, line.end_ms)
        if scan_end <= scan_start:
            continue
        matched: list[dict[str, object]] = []
        sample_ms = scan_start
        while sample_ms <= scan_end:
            if pause_check:
                pause_check()
            frame_path = frame_dir / f"{line.index:04d}_{sample_ms:07d}.png"
            crop_path = crop_dir / f"{line.index:04d}_{sample_ms:07d}.png"
            try:
                _extract_frame(
                    video_path,
                    frame_path,
                    sample_ms,
                    ffmpeg_path=settings.ffmpeg_path,
                    timeout_sec=settings.lightweight_ffmpeg_execution_timeout_sec,
                    termination_grace_sec=settings.media_termination_grace_sec,
                )
                _crop_and_preprocess(frame_path, crop_path, meta=meta, settings=settings)
                ocr_text, confidence = _recognize(runner, crop_path)
                similarity = _text_similarity(line.text, ocr_text)
                if (
                    _has_letters(ocr_text)
                    and confidence >= settings.ocr_min_confidence
                    and similarity >= settings.ocr_refine_match_threshold
                ):
                    matched.append(
                        {
                            "sample_ms": sample_ms,
                            "ocr_text": ocr_text,
                            "confidence": round(confidence, 4),
                            "similarity": round(similarity, 4),
                        }
                    )
            except RetryableOCRError:
                raise
            except Exception:
                pass
            sample_ms += settings.ocr_refine_scan_step_ms
        if pause_check:
            pause_check()

        if not matched:
            continue
        first = int(matched[0]["sample_ms"])
        last = int(matched[-1]["sample_ms"])
        new_start = max(0, min(line.start_ms, first) if line.start_ms > 250 else first - settings.ocr_refine_pad_ms)
        if line.end_ms - line.start_ms >= settings.ocr_refine_min_duration_ms:
            new_start = max(0, first - settings.ocr_refine_pad_ms)
        if len(matched) == 1:
            candidate_end = line.end_ms
        else:
            candidate_end = last + settings.ocr_refine_scan_step_ms
        new_end = min(line.end_ms, max(candidate_end, new_start + 500))
        if new_end <= new_start:
            new_end = min(meta.duration_ms, new_start + 500)
        if abs(new_start - line.start_ms) < 100 and abs(new_end - line.end_ms) < 100:
            continue
        by_index[line.index] = SubtitleLine(
            index=line.index,
            start_ms=new_start,
            end_ms=new_end,
            text=line.text,
        )
        refinements.append(
            TimingRefinement(
                index=line.index,
                old_start_ms=line.start_ms,
                old_end_ms=line.end_ms,
                new_start_ms=new_start,
                new_end_ms=new_end,
                matched_samples=matched,
                reason="ocr_detected_visible_subtitle_window",
            )
        )

    refined = [by_index[line.index] for line in lines]
    return reindex_lines(refined), refinements
