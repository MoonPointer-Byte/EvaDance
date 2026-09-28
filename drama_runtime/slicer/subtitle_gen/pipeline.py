from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from slicer.llm_client import LLMClient
from slicer.models import EpisodeSubtitle, SubtitleLine, VideoMeta
from slicer.subtitle_gen.asr import transcribe_audio
from slicer.subtitle_gen.merge import MergeResult, merge_asr_ocr
from slicer.subtitle_gen.ocr import OCRCue, RetryableOCRError, refine_timings_with_ocr, run_ocr_for_lines
from slicer.subtitle_gen.quality import SubtitleQualityReport, build_quality_report
from slicer.subtitle_gen.settings import SubtitleGenSettings
from slicer.subtitle_gen.srt_utils import write_srt
from slicer.subtitle_gen.video import extract_audio_16k, probe_video


@dataclass
class SubtitlePipelineResult:
    episode: int
    video_path: Path
    work_dir: Path
    output_dir: Path
    meta: VideoMeta
    asr_engine_used: str
    episode_subtitle: EpisodeSubtitle
    final_srt_path: Path
    final_json_path: Path
    report_path: Path
    quality: SubtitleQualityReport
    warnings: list[str]


def _dump_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if hasattr(payload, "model_dump"):
        data = payload.model_dump()
    elif hasattr(payload, "to_dict"):
        data = payload.to_dict()
    else:
        data = payload
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class SubtitlePipeline:
    def __init__(
        self,
        *,
        settings: SubtitleGenSettings,
        work_root: Path,
        output_root: Path,
        llm_client: LLMClient | None = None,
        require_ocr: bool = False,
    ) -> None:
        self.settings = settings
        self.work_root = work_root
        self.output_root = output_root
        self.llm_client = llm_client
        self.require_ocr = require_ocr

    def process_video(
        self,
        *,
        episode: int,
        video_path: Path,
        pause_check: Callable[[], None] | None = None,
    ) -> SubtitlePipelineResult:
        ep_name = f"ep{episode:02d}"
        work_dir = self.work_root / ep_name
        output_dir = self.output_root / ep_name
        work_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)
        warnings: list[str] = []

        if pause_check:
            pause_check()
        meta = probe_video(
            video_path,
            episode=episode,
            ffprobe_path=self.settings.ffprobe_path,
            timeout_sec=self.settings.ffprobe_execution_timeout_sec,
            termination_grace_sec=self.settings.media_termination_grace_sec,
        )
        _dump_json(work_dir / "video_meta.json", meta)

        if pause_check:
            pause_check()
        audio_path = work_dir / "audio16k.wav"
        extract_audio_16k(
            video_path,
            audio_path,
            ffmpeg_path=self.settings.ffmpeg_path,
            timeout_sec=self.settings.ffmpeg_execution_timeout_sec,
            termination_grace_sec=self.settings.media_termination_grace_sec,
        )

        if pause_check:
            pause_check()
        asr_lines, asr_engine_used = transcribe_audio(audio_path, settings=self.settings, work_dir=work_dir)
        asr_lines = _drop_non_dialogue_lines(asr_lines)
        _dump_json(work_dir / "asr_lines.json", [line.model_dump() for line in asr_lines])
        write_srt(asr_lines, work_dir / "asr_raw.srt")

        timing_refinements = []
        try:
            asr_lines, timing_refinements = refine_timings_with_ocr(
                video_path=video_path,
                lines=asr_lines,
                meta=meta,
                settings=self.settings,
                work_dir=work_dir,
                pause_check=pause_check,
            )
        except Exception as exc:
            if _is_pause_signal(exc):
                raise
            if isinstance(exc, RetryableOCRError):
                raise
            if self.require_ocr:
                raise
            warnings.append(f"OCR timing refinement skipped: {exc}")
        _dump_json(work_dir / "timing_refinements.json", [item.to_dict() for item in timing_refinements])
        if timing_refinements:
            _dump_json(work_dir / "asr_lines_refined.json", [line.model_dump() for line in asr_lines])
            write_srt(asr_lines, work_dir / "asr_refined.srt")

        ocr_records: list[OCRCue] = []
        try:
            ocr_records = run_ocr_for_lines(
                video_path=video_path,
                lines=asr_lines,
                meta=meta,
                settings=self.settings,
                work_dir=work_dir,
                pause_check=pause_check,
            )
        except Exception as exc:
            if _is_pause_signal(exc):
                raise
            if isinstance(exc, RetryableOCRError):
                raise
            if self.require_ocr:
                raise
            warnings.append(f"OCR skipped: {exc}")
        _dump_json(work_dir / "ocr_records.json", [record.to_dict() for record in ocr_records])

        if pause_check:
            pause_check()
        merge_result: MergeResult = merge_asr_ocr(
            asr_lines=asr_lines,
            ocr_records=ocr_records,
            settings=self.settings,
            llm_client=self.llm_client,
        )
        _dump_json(work_dir / "merge_decisions.json", [decision.to_dict() for decision in merge_result.decisions])
        if merge_result.llm_error:
            warnings.append(f"LLM merge failed, used heuristic fallback: {merge_result.llm_error}")

        source = "asr_ocr_merged" if ocr_records else "asr"
        final_lines, applied_overrides = _apply_manual_overrides(
            episode=episode,
            lines=merge_result.lines,
            overrides_file=self.settings.manual_overrides_file,
        )
        _dump_json(work_dir / "manual_overrides_applied.json", applied_overrides)
        decisions_for_quality = _decisions_after_manual_overrides(merge_result.decisions, applied_overrides)
        final_lines = _fix_line_timings(final_lines)
        episode_subtitle = EpisodeSubtitle(
            episode=episode,
            lines=final_lines,
            subtitle_missing=False,
            subtitle_source=source,
        )
        final_srt_path = output_dir / f"{ep_name}.srt"
        final_json_path = output_dir / f"{ep_name}.json"
        write_srt(final_lines, final_srt_path)
        _dump_json(final_json_path, episode_subtitle)

        if pause_check:
            pause_check()
        quality = build_quality_report(
            episode=episode,
            meta=meta,
            asr_lines=asr_lines,
            ocr_records=ocr_records,
            decisions=decisions_for_quality,
        )
        _dump_json(output_dir / f"{ep_name}_quality.json", quality)
        report_path = output_dir / f"{ep_name}_report.md"
        report_path.write_text(
            _render_episode_report(
                meta=meta,
                asr_engine_used=asr_engine_used,
                quality=quality,
                warnings=warnings,
                decisions=decisions_for_quality,
            ),
            encoding="utf-8",
        )
        return SubtitlePipelineResult(
            episode=episode,
            video_path=video_path,
            work_dir=work_dir,
            output_dir=output_dir,
            meta=meta,
            asr_engine_used=asr_engine_used,
            episode_subtitle=episode_subtitle,
            final_srt_path=final_srt_path,
            final_json_path=final_json_path,
            report_path=report_path,
            quality=quality,
            warnings=warnings,
        )


def _is_pause_signal(exc: Exception) -> bool:
    return exc.__class__.__name__ == "TaskPaused"


def _fix_line_timings(lines: list[SubtitleLine]) -> list[SubtitleLine]:
    fixed: list[SubtitleLine] = []
    previous_end = 0
    for i, line in enumerate(lines, start=1):
        start = max(0, line.start_ms)
        end = max(start + 100, line.end_ms)
        if fixed and start < previous_end:
            start = previous_end
            end = max(start + 100, end)
        fixed.append(SubtitleLine(index=i, start_ms=start, end_ms=end, text=line.text))
        previous_end = end
    return fixed


def _drop_non_dialogue_lines(lines: list[SubtitleLine]) -> list[SubtitleLine]:
    kept: list[SubtitleLine] = []
    for line in lines:
        text = line.text.strip()
        clean = text.lower().strip("*[]() ")
        is_wrapped = (
            (text.startswith("*") and text.endswith("*"))
            or (text.startswith("[") and text.endswith("]"))
            or (text.startswith("(") and text.endswith(")"))
        )
        is_music = "♪" in text or clean in {"music", "sad music", "dramatic music"} or (
            is_wrapped and any(token in clean for token in ("music", "song", "sfx", "sound", "applause"))
        )
        if not is_music:
            kept.append(line)
    return [
        SubtitleLine(index=i, start_ms=line.start_ms, end_ms=line.end_ms, text=line.text)
        for i, line in enumerate(kept, start=1)
    ]


def _apply_manual_overrides(
    *,
    episode: int,
    lines: list[SubtitleLine],
    overrides_file: str | None,
) -> tuple[list[SubtitleLine], list[dict[str, object]]]:
    if not overrides_file:
        return lines, []
    path = Path(overrides_file)
    if not path.exists():
        return lines, [{"warning": f"manual overrides file not found: {path}"}]
    data = json.loads(path.read_text(encoding="utf-8"))
    episode_overrides = data.get(str(episode)) or data.get(f"{episode:02d}") or {}
    if not episode_overrides:
        return lines, []
    output: list[SubtitleLine] = []
    applied: list[dict[str, object]] = []
    for line in lines:
        override = episode_overrides.get(str(line.index)) or episode_overrides.get(line.index)
        if override is None:
            output.append(line)
            continue
        if isinstance(override, str):
            override = {"text": override}
        if override.get("drop"):
            applied.append({"index": line.index, "action": "drop", "old_text": line.text, "reason": override.get("reason", "")})
            continue
        new_line = SubtitleLine(
            index=line.index,
            start_ms=int(override.get("start_ms", line.start_ms)),
            end_ms=int(override.get("end_ms", line.end_ms)),
            text=str(override.get("text", line.text)),
        )
        output.append(new_line)
        applied.append(
            {
                "index": line.index,
                "action": "replace",
                "old_text": line.text,
                "new_text": new_line.text,
                "reason": override.get("reason", ""),
            }
        )
    return [
        SubtitleLine(index=i, start_ms=line.start_ms, end_ms=line.end_ms, text=line.text)
        for i, line in enumerate(output, start=1)
    ], applied


def _decisions_after_manual_overrides(decisions, applied_overrides: list[dict[str, object]]):
    if not applied_overrides:
        return decisions
    by_index = {int(item["index"]): item for item in applied_overrides if "index" in item}
    output = []
    for decision in decisions:
        override = by_index.get(decision.index)
        if not override:
            output.append(decision)
            continue
        output.append(
            replace(
                decision,
                merged_text=str(override.get("new_text", "")) or decision.merged_text,
                source="manual",
                reason=str(override.get("reason", "manual_override")) or "manual_override",
            )
        )
    return output


def _render_episode_report(
    *,
    meta: VideoMeta,
    asr_engine_used: str,
    quality: SubtitleQualityReport,
    warnings: list[str],
    decisions,
) -> str:
    changed = [decision for decision in decisions if decision.source == "ocr"]
    manual = [decision for decision in decisions if decision.source == "manual"]
    low = [
        decision
        for decision in decisions
        if sum(ch.isalpha() for ch in decision.ocr_text) >= 2 and decision.similarity < 0.45
    ]
    lines = [
        f"# Episode {quality.episode:02d} Subtitle Report",
        "",
        f"- Video: `{meta.width}x{meta.height}`, {meta.duration_ms / 1000:.2f}s, aspect `{meta.aspect}`",
        f"- ASR engine: `{asr_engine_used}`",
        f"- Status: `{quality.status}`",
        f"- Lines: {quality.line_count}",
        f"- OCR coverage: {quality.ocr_text_count}/{quality.sampled_ocr_count} ({quality.ocr_coverage_ratio:.1%})",
        f"- Avg OCR confidence: {quality.avg_ocr_confidence:.2f}",
        f"- Avg ASR/OCR similarity: {quality.avg_asr_ocr_similarity:.2f}",
        f"- OCR adopted lines: {quality.ocr_adopted_count}",
        f"- Low-similarity sampled lines: {quality.low_similarity_count}",
        f"- Partial-subtitle risk lines: {quality.partial_subtitle_risk_count}",
        "",
        "## Notes",
    ]
    lines.extend([f"- {note}" for note in quality.notes])
    if warnings:
        lines.append("")
        lines.append("## Warnings")
        lines.extend([f"- {warning}" for warning in warnings])
    if changed:
        lines.append("")
        lines.append("## OCR-Adopted Lines")
        for decision in changed[:20]:
            lines.append(
                f"- {decision.index}: ASR=`{decision.asr_text}` OCR=`{decision.ocr_text}` -> `{decision.merged_text}`"
            )
    if manual:
        lines.append("")
        lines.append("## Manual Overrides")
        for decision in manual[:20]:
            lines.append(f"- {decision.index}: `{decision.merged_text}` ({decision.reason})")
    if low:
        lines.append("")
        lines.append("## Low-Similarity Samples")
        for decision in low[:20]:
            lines.append(
                f"- {decision.index}: sim={decision.similarity:.2f} conf={decision.ocr_confidence:.2f} "
                f"ASR=`{decision.asr_text}` OCR=`{decision.ocr_text}`"
            )
    return "\n".join(lines) + "\n"
