from __future__ import annotations

from dataclasses import asdict, dataclass
from statistics import mean

from slicer.models import SubtitleLine, VideoMeta
from slicer.subtitle_gen.merge import MergeDecision
from slicer.subtitle_gen.ocr import OCRCue


def _has_letters(text: str) -> bool:
    return sum(ch.isalpha() for ch in text) >= 2


@dataclass
class SubtitleQualityReport:
    episode: int
    duration_ms: int
    line_count: int
    asr_coverage_ratio: float
    sampled_ocr_count: int
    ocr_text_count: int
    ocr_coverage_ratio: float
    avg_ocr_confidence: float
    avg_asr_ocr_similarity: float
    ocr_adopted_count: int
    low_similarity_count: int
    partial_subtitle_risk_count: int
    long_gap_count: int
    status: str
    notes: list[str]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def build_quality_report(
    *,
    episode: int,
    meta: VideoMeta,
    asr_lines: list[SubtitleLine],
    ocr_records: list[OCRCue],
    decisions: list[MergeDecision],
) -> SubtitleQualityReport:
    speech_ms = sum(max(0, line.end_ms - line.start_ms) for line in asr_lines)
    sampled = [record for record in ocr_records if record.error != "not_sampled"]
    with_text = [record for record in sampled if _has_letters(record.ocr_text)]
    sampled_count = len(sampled)
    ocr_text_count = len(with_text)
    similarities = [decision.similarity for decision in decisions if decision.ocr_text]
    confidences = [record.confidence for record in with_text]
    ocr_adopted = [decision for decision in decisions if decision.source == "ocr"]
    partial_risks = [decision for decision in decisions if decision.reason == "ocr_partial_subtitle"]
    low_similarity = [
        decision
        for decision in decisions
        if _has_letters(decision.ocr_text) and decision.similarity < 0.45 and decision.ocr_confidence >= 0.35
    ]
    long_gaps = 0
    previous_end = None
    for line in asr_lines:
        if previous_end is not None and line.start_ms - previous_end > 3500:
            long_gaps += 1
        previous_end = line.end_ms

    ocr_coverage = ocr_text_count / sampled_count if sampled_count else 0.0
    avg_similarity = mean(similarities) if similarities else 0.0
    avg_confidence = mean(confidences) if confidences else 0.0
    asr_coverage = speech_ms / meta.duration_ms if meta.duration_ms else 0.0

    notes: list[str] = []
    status = "pass"
    if not asr_lines:
        status = "fail"
        notes.append("ASR produced no subtitle lines.")
    if sampled_count and ocr_coverage < 0.35:
        status = "review" if status == "pass" else status
        notes.append("OCR found text on fewer than 35% of sampled subtitle frames; check ROI/crop.")
    if similarities and avg_similarity < 0.45:
        status = "review" if status == "pass" else status
        notes.append("Average ASR/OCR similarity is low; manual spot-check recommended.")
    if partial_risks:
        status = "review" if status == "pass" else status
        notes.append("Some ASR lines appear to contain extra neighboring speech beyond the OCR subtitle.")
    if long_gaps > max(3, len(asr_lines) // 4):
        notes.append("Several long no-dialogue gaps detected; acceptable for action scenes but worth spot-checking.")
    if not notes:
        notes.append("ASR timing and OCR verification metrics are within the configured thresholds.")

    return SubtitleQualityReport(
        episode=episode,
        duration_ms=meta.duration_ms,
        line_count=len(asr_lines),
        asr_coverage_ratio=round(asr_coverage, 4),
        sampled_ocr_count=sampled_count,
        ocr_text_count=ocr_text_count,
        ocr_coverage_ratio=round(ocr_coverage, 4),
        avg_ocr_confidence=round(avg_confidence, 4),
        avg_asr_ocr_similarity=round(avg_similarity, 4),
        ocr_adopted_count=len(ocr_adopted),
        low_similarity_count=len(low_similarity),
        partial_subtitle_risk_count=len(partial_risks),
        long_gap_count=long_gaps,
        status=status,
        notes=notes,
    )
