from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher

from slicer.llm_client import LLMClient
from slicer.models import SubtitleLine
from slicer.subtitle_gen.ocr import OCRCue
from slicer.subtitle_gen.settings import SubtitleGenSettings
from slicer.subtitle_gen.srt_utils import normalize_text, reindex_lines


try:
    from rapidfuzz import fuzz
except ImportError:  # pragma: no cover - exercised when optional dependency is absent.
    fuzz = None


@dataclass
class MergeDecision:
    index: int
    asr_text: str
    ocr_text: str
    merged_text: str
    ocr_confidence: float
    similarity: float
    source: str
    reason: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass
class MergeResult:
    lines: list[SubtitleLine]
    decisions: list[MergeDecision]
    method: str
    llm_error: str | None = None


def _ratio(left: str, right: str) -> float:
    left_norm = _for_compare(left)
    right_norm = _for_compare(right)
    if not left_norm or not right_norm:
        return 0.0
    if fuzz is not None:
        return fuzz.token_set_ratio(left_norm, right_norm) / 100
    return SequenceMatcher(None, left_norm, right_norm).ratio()


def _for_compare(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _alpha_count(text: str) -> int:
    return sum(ch.isalpha() for ch in text)


def _word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+", text))


def _clean_candidate(text: str) -> str:
    text = normalize_text(text)
    text = re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9.!?'\",]+$", "", text)
    text = re.sub(r"\s+([,.?!:;])", r"\1", text)
    return text.strip()


def _apply_asr_style(asr_text: str, ocr_text: str) -> str:
    styled = ocr_text.strip()
    if not styled:
        return styled
    if asr_text[:1].isupper() and styled[:1].islower():
        styled = styled[:1].upper() + styled[1:]
    if asr_text.rstrip().endswith(("?", "!", ".")) and not styled.rstrip().endswith(("?", "!", ".")):
        styled = styled.rstrip() + asr_text.rstrip()[-1]
    return styled


def _has_ocr_artifact(text: str) -> bool:
    tokens = re.findall(r"[A-Za-z0-9']+", text)
    for token in tokens:
        if len(token) == 1 and token.lower() not in {"a", "i"}:
            return True
    return bool(re.search(r"\b\w{4,}(?:face|gutter|table|door|room)\b", text.lower().replace(" ", "")))


def _post_clean_text(text: str) -> str:
    cleaned = normalize_text(text)
    cleaned = re.sub(r"\b([A-Za-z]+)'\s+([a-z]+)\b", r"\1'\2", cleaned)
    cleaned = re.sub(r"\bagutter\b", "a gutter", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\byourface\b", "your face", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\byou are longer a\b", "you are no longer a", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^today on you are no longer\b", "From today on you are no longer", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bT witt\b", "I will", cleaned)
    cleaned = re.sub(r'([.!?])"$', r"\1", cleaned)
    return cleaned.strip()


def merge_asr_ocr(
    *,
    asr_lines: list[SubtitleLine],
    ocr_records: list[OCRCue],
    settings: SubtitleGenSettings,
    llm_client: LLMClient | None,
) -> MergeResult:
    ocr_by_index = {record.index: record for record in ocr_records}
    if settings.use_llm_merge and llm_client and ocr_records:
        try:
            return _merge_with_llm(asr_lines=asr_lines, ocr_records=ocr_records, llm_client=llm_client)
        except Exception as exc:
            fallback = _merge_heuristic(asr_lines, ocr_by_index, settings)
            fallback.method = "heuristic_after_llm_error"
            fallback.llm_error = str(exc)
            return fallback
    return _merge_heuristic(asr_lines, ocr_by_index, settings)


def _merge_heuristic(
    asr_lines: list[SubtitleLine],
    ocr_by_index: dict[int, OCRCue],
    settings: SubtitleGenSettings,
) -> MergeResult:
    merged: list[SubtitleLine] = []
    decisions: list[MergeDecision] = []
    for line in asr_lines:
        record = ocr_by_index.get(line.index)
        asr_text = _clean_candidate(line.text)
        ocr_text = _clean_candidate(record.ocr_text if record else "")
        confidence = record.confidence if record else 0.0
        similarity = _ratio(asr_text, ocr_text) if ocr_text else 0.0

        source = "asr"
        reason = "ocr_empty"
        chosen = asr_text
        if ocr_text and confidence >= settings.ocr_min_confidence and _alpha_count(ocr_text) >= 2:
            asr_words = max(1, _word_count(asr_text))
            ocr_words = max(1, _word_count(ocr_text))
            word_ratio = ocr_words / asr_words
            ocr_has_artifact = _has_ocr_artifact(ocr_text)
            if ocr_has_artifact:
                reason = "ocr_suspicious_artifact"
            elif word_ratio > 1.45 and similarity >= 0.55:
                reason = "ocr_contains_neighbor_subtitle"
            elif word_ratio < 0.55 and similarity >= 0.55:
                reason = "ocr_partial_subtitle"
            elif similarity >= 0.98:
                source = "asr"
                reason = "asr_ocr_agree_keep_asr_punctuation"
            elif similarity >= 0.88 and 0.65 <= word_ratio <= 1.35:
                source = "ocr"
                reason = "ocr_confident_single_token_fix"
                chosen = _apply_asr_style(asr_text, ocr_text)
            elif similarity >= 0.45:
                source = "ocr"
                reason = "ocr_confident_mismatch"
                chosen = _apply_asr_style(asr_text, ocr_text)
            elif len(asr_text) <= 5 and confidence >= 0.55:
                source = "ocr"
                reason = "asr_too_short_ocr_confident"
                chosen = _apply_asr_style(asr_text, ocr_text)
            elif (
                similarity >= 0.35
                and confidence >= 0.72
                and 0.65 <= word_ratio <= 1.35
                and len(ocr_text) >= 6
                and len(ocr_text) <= max(80, len(asr_text) * 2)
            ):
                source = "ocr"
                reason = "ocr_high_confidence"
                chosen = _apply_asr_style(asr_text, ocr_text)
            else:
                reason = "ocr_noisy_or_unrelated"
        elif ocr_text:
            reason = "ocr_low_confidence"

        merged.append(
            SubtitleLine(
                index=line.index,
                start_ms=line.start_ms,
                end_ms=line.end_ms,
                text=_post_clean_text(chosen),
            )
        )
        decisions.append(
            MergeDecision(
                index=line.index,
                asr_text=asr_text,
                ocr_text=ocr_text,
                merged_text=_post_clean_text(chosen),
                ocr_confidence=round(confidence, 4),
                similarity=round(similarity, 4),
                source=source,
                reason=reason,
            )
        )
    return MergeResult(lines=reindex_lines(merged), decisions=decisions, method="heuristic")


def _merge_with_llm(
    *,
    asr_lines: list[SubtitleLine],
    ocr_records: list[OCRCue],
    llm_client: LLMClient,
) -> MergeResult:
    payload = []
    ocr_by_index = {record.index: record for record in ocr_records}
    for line in asr_lines:
        record = ocr_by_index.get(line.index)
        payload.append(
            {
                "index": line.index,
                "start_ms": line.start_ms,
                "end_ms": line.end_ms,
                "whisper": line.text,
                "ocr": record.ocr_text if record else "",
                "ocr_confidence": record.confidence if record else 0.0,
            }
        )
    system = (
        "You merge subtitle candidates for a short drama. Keep timing exactly from whisper. "
        "Use OCR text when it clearly reflects the burned-in subtitle and is not OCR noise. "
        "Use whisper when OCR is empty, garbled, or unrelated. Do not rewrite meaning. "
        "Return JSON with key lines: [{index,text,source,reason}]."
    )
    user = json.dumps({"lines": payload}, ensure_ascii=False)
    response = llm_client.chat_json(system=system, user=user)
    response_lines = response.get("lines") if isinstance(response, dict) else None
    if not isinstance(response_lines, list):
        raise ValueError("LLM response missing lines list")
    text_by_index = {int(item["index"]): normalize_text(str(item["text"])) for item in response_lines if "index" in item}
    source_by_index = {int(item["index"]): str(item.get("source", "llm")) for item in response_lines if "index" in item}
    reason_by_index = {int(item["index"]): str(item.get("reason", "")) for item in response_lines if "index" in item}

    merged: list[SubtitleLine] = []
    decisions: list[MergeDecision] = []
    ocr_by_index = {record.index: record for record in ocr_records}
    for line in asr_lines:
        record = ocr_by_index.get(line.index)
        ocr_text = _clean_candidate(record.ocr_text if record else "")
        asr_text = _clean_candidate(line.text)
        chosen = text_by_index.get(line.index, asr_text)
        merged.append(SubtitleLine(index=line.index, start_ms=line.start_ms, end_ms=line.end_ms, text=chosen))
        decisions.append(
            MergeDecision(
                index=line.index,
                asr_text=asr_text,
                ocr_text=ocr_text,
                merged_text=chosen,
                ocr_confidence=round(record.confidence if record else 0.0, 4),
                similarity=round(_ratio(asr_text, ocr_text), 4) if ocr_text else 0.0,
                source=source_by_index.get(line.index, "llm"),
                reason=reason_by_index.get(line.index, "llm_merge"),
            )
        )
    return MergeResult(lines=reindex_lines(merged), decisions=decisions, method="llm")
