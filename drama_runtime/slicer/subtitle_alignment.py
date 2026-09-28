from __future__ import annotations

from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path
from statistics import mean

from slicer.models import SubtitleLine
from slicer.subtitle_gen.ocr import (
    OCRError,
    PaddleOCRRunner,
    RetryableOCRError,
    _crop_and_preprocess,
    _extract_frame,
    _has_letters,
    _text_similarity,
)
from slicer.subtitle_gen.settings import SubtitleGenSettings
from slicer.subtitle_gen.video import probe_video


@dataclass
class SRTAlignmentSample:
    index: int
    start_ms: int
    end_ms: int
    sample_ms: int
    srt_text: str
    ocr_text: str
    confidence: float
    similarity: float
    crop_path: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass
class SRTAlignmentReport:
    episode: int
    status: str
    line_count: int
    sampled_count: int
    readable_ocr_count: int
    avg_similarity: float
    pass_ratio: float
    low_similarity_count: int
    notes: list[str]
    samples: list[SRTAlignmentSample]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @property
    def should_regenerate(self) -> bool:
        return self.status == "fail"


def validate_srt_ocr_alignment(
    *,
    episode: int,
    video_path: Path,
    srt_lines: list[SubtitleLine],
    settings: SubtitleGenSettings,
    work_dir: Path,
) -> SRTAlignmentReport:
    """Validate uploaded SRT timing/text against burned-in subtitles sampled from video frames."""

    candidates = _candidate_lines(srt_lines)
    if not candidates:
        return unchecked_srt_alignment_report(
            episode=episode,
            line_count=len(srt_lines),
            note="没有可用于 OCR 对齐抽样的有效字幕行。",
        )

    try:
        meta = probe_video(
            video_path,
            episode=episode,
            ffprobe_path=settings.ffprobe_path,
            timeout_sec=settings.ffprobe_execution_timeout_sec,
            termination_grace_sec=settings.media_termination_grace_sec,
        )
    except Exception as exc:
        return unchecked_srt_alignment_report(
            episode=episode,
            line_count=len(srt_lines),
            note=f"无法读取视频元信息，已跳过上传 SRT 的 OCR 对齐校验：{exc}",
        )

    selected = _evenly_sample(candidates, settings.srt_ocr_align_sample_count)
    try:
        runner = PaddleOCRRunner(lang=settings.ocr_lang)
        if hasattr(runner, "execution_timeout_sec"):
            runner.execution_timeout_sec = settings.ocr_execution_timeout_sec
        if hasattr(runner, "queue_timeout_sec"):
            runner.queue_timeout_sec = settings.ocr_queue_timeout_sec
    except OCRError as exc:
        return unchecked_srt_alignment_report(
            episode=episode,
            line_count=len(srt_lines),
            note=f"OCR 引擎不可用，已跳过上传 SRT 的对齐校验：{exc}",
        )
    except Exception as exc:
        return unchecked_srt_alignment_report(
            episode=episode,
            line_count=len(srt_lines),
            note=f"OCR 初始化失败，已跳过上传 SRT 的对齐校验：{exc}",
        )

    frame_dir = work_dir / "frames"
    crop_dir = work_dir / "crops"
    samples: list[SRTAlignmentSample] = []
    for line in selected:
        sample_ms = _sample_time_ms(line, duration_ms=meta.duration_ms)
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
            ocr_text, confidence = runner.recognize(crop_path)
            similarity = _alignment_similarity(line.text, ocr_text)
            samples.append(
                SRTAlignmentSample(
                    index=line.index,
                    start_ms=line.start_ms,
                    end_ms=line.end_ms,
                    sample_ms=sample_ms,
                    srt_text=line.text,
                    ocr_text=ocr_text,
                    confidence=round(confidence, 4),
                    similarity=round(similarity, 4),
                    crop_path=str(crop_path),
                )
            )
        except RetryableOCRError:
            raise
        except Exception as exc:
            samples.append(
                SRTAlignmentSample(
                    index=line.index,
                    start_ms=line.start_ms,
                    end_ms=line.end_ms,
                    sample_ms=sample_ms,
                    srt_text=line.text,
                    ocr_text="",
                    confidence=0.0,
                    similarity=0.0,
                    crop_path=str(crop_path),
                    error=str(exc),
                )
            )

    return _build_alignment_report(
        episode=episode,
        line_count=len(srt_lines),
        samples=samples,
        settings=settings,
    )


def unchecked_srt_alignment_report(*, episode: int, line_count: int, note: str) -> SRTAlignmentReport:
    return SRTAlignmentReport(
        episode=episode,
        status="unchecked",
        line_count=line_count,
        sampled_count=0,
        readable_ocr_count=0,
        avg_similarity=0.0,
        pass_ratio=0.0,
        low_similarity_count=0,
        notes=[note],
        samples=[],
    )


def render_srt_alignment_report(report: SRTAlignmentReport) -> str:
    lines = [
        f"# ep{report.episode:02d} 上传 SRT OCR 对齐校验",
        "",
        f"- 状态: `{report.status}`",
        f"- 字幕行数: {report.line_count}",
        f"- OCR 抽样: {report.readable_ocr_count}/{report.sampled_count}",
        f"- 平均相似度: {report.avg_similarity:.2f}",
        f"- 通过比例: {report.pass_ratio:.0%}",
        f"- 低匹配样本: {report.low_similarity_count}",
        "",
        "## 结论",
    ]
    lines.extend(f"- {note}" for note in report.notes)
    if report.samples:
        lines.extend(
            [
                "",
                "## 抽样明细",
                "",
                "| 行号 | 时间点(ms) | SRT 文本 | OCR 文本 | 置信度 | 相似度 | 备注 |",
                "|---:|---:|---|---|---:|---:|---|",
            ]
        )
        for sample in report.samples:
            note = sample.error or ""
            lines.append(
                f"| {sample.index} | {sample.sample_ms} | {_md_cell(sample.srt_text)} | "
                f"{_md_cell(sample.ocr_text)} | {sample.confidence:.2f} | "
                f"{sample.similarity:.2f} | {_md_cell(note)} |"
            )
    return "\n".join(lines) + "\n"


def _build_alignment_report(
    *,
    episode: int,
    line_count: int,
    samples: list[SRTAlignmentSample],
    settings: SubtitleGenSettings,
) -> SRTAlignmentReport:
    readable = [
        sample
        for sample in samples
        if sample.error is None and _has_letters(sample.ocr_text) and sample.confidence >= settings.ocr_min_confidence
    ]
    sampled_count = len(samples)
    readable_count = len(readable)
    threshold = settings.srt_ocr_align_match_threshold
    passed = [sample for sample in readable if sample.similarity >= threshold]
    low_similarity_count = readable_count - len(passed)
    avg_similarity = mean(sample.similarity for sample in readable) if readable else 0.0
    pass_ratio = len(passed) / readable_count if readable_count else 0.0
    min_readable = min(settings.srt_ocr_align_min_readable, sampled_count)

    notes: list[str] = []
    if readable_count == 0:
        status = "unchecked"
        notes.append("OCR 未能在抽样帧中读到足够文本，上传 SRT 已保留，但建议人工抽查。")
    elif readable_count < min_readable:
        status = "warning"
        notes.append(
            f"OCR 可读样本只有 {readable_count}/{sampled_count}，低于校验所需的 {min_readable} 条；"
            "上传 SRT 已保留，但建议人工抽查。"
        )
    elif avg_similarity >= threshold and pass_ratio >= settings.srt_ocr_align_min_pass_ratio:
        status = "pass"
        notes.append("上传 SRT 与画面硬字幕的抽样 OCR 对齐通过。")
    else:
        status = "fail"
        notes.append(
            "subtitle_offset_warning: 上传 SRT 与画面硬字幕低匹配，疑似错位、错集或文本版本不一致。"
        )

    if any(sample.error for sample in samples):
        error_count = sum(1 for sample in samples if sample.error)
        notes.append(f"{error_count} 个抽样点截帧或 OCR 失败，详情见抽样明细。")

    return SRTAlignmentReport(
        episode=episode,
        status=status,
        line_count=line_count,
        sampled_count=sampled_count,
        readable_ocr_count=readable_count,
        avg_similarity=round(avg_similarity, 4),
        pass_ratio=round(pass_ratio, 4),
        low_similarity_count=low_similarity_count,
        notes=notes,
        samples=samples,
    )


def _candidate_lines(lines: list[SubtitleLine]) -> list[SubtitleLine]:
    return [
        line
        for line in lines
        if line.end_ms > line.start_ms and _has_letters(line.text) and not _looks_like_non_dialogue(line.text)
    ]


def _looks_like_non_dialogue(text: str) -> bool:
    clean = text.strip().lower()
    if not clean:
        return True
    if "♪" in clean:
        return True
    wrapped = (
        (clean.startswith("[") and clean.endswith("]"))
        or (clean.startswith("(") and clean.endswith(")"))
        or (clean.startswith("*") and clean.endswith("*"))
    )
    return wrapped and any(token in clean for token in ("music", "song", "sound", "sfx", "applause"))


def _evenly_sample(lines: list[SubtitleLine], count: int) -> list[SubtitleLine]:
    if count >= len(lines):
        return lines
    count = max(1, count)
    if count == 1:
        return [lines[len(lines) // 2]]
    indexes = [round(i * (len(lines) - 1) / (count - 1)) for i in range(count)]
    output: list[SubtitleLine] = []
    seen: set[int] = set()
    for index in indexes:
        if index in seen:
            continue
        seen.add(index)
        output.append(lines[index])
    return output


def _sample_time_ms(line: SubtitleLine, *, duration_ms: int) -> int:
    midpoint = (line.start_ms + line.end_ms) // 2
    sample_ms = max(line.start_ms + 120, midpoint)
    if duration_ms > 0:
        return min(sample_ms, max(0, duration_ms - 1))
    return sample_ms


def _alignment_similarity(left: str, right: str) -> float:
    base = _text_similarity(left, right)
    left_norm = _unicode_compare_text(left)
    right_norm = _unicode_compare_text(right)
    if not left_norm or not right_norm:
        return base
    char_similarity = SequenceMatcher(None, left_norm, right_norm).ratio()
    length_ratio = min(len(left_norm), len(right_norm)) / max(len(left_norm), len(right_norm))
    adjusted_base = base * (0.6 + 0.4 * length_ratio)
    return max(char_similarity, adjusted_base)


def _unicode_compare_text(value: str) -> str:
    chars = [ch.lower() if ch.isalnum() else " " for ch in value]
    return " ".join("".join(chars).split())


def _md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ").strip()
