from slicer.models import SubtitleLine
from slicer.subtitle_gen.merge import merge_asr_ocr
from slicer.subtitle_gen.ocr import OCRCue
from slicer.subtitle_gen.settings import SubtitleGenSettings


def test_merge_adopts_confident_ocr_mismatch() -> None:
    settings = SubtitleGenSettings(use_llm_merge=False)
    result = merge_asr_ocr(
        asr_lines=[SubtitleLine(index=1, start_ms=0, end_ms=1000, text="Daddy's little assistant")],
        ocr_records=[
            OCRCue(
                index=1,
                start_ms=0,
                end_ms=1000,
                sample_ms=500,
                asr_text="Daddy's little assistant",
                ocr_text="Daddy's Little Assassin",
                confidence=0.9,
            )
        ],
        settings=settings,
        llm_client=None,
    )
    assert result.lines[0].text == "Daddy's Little Assassin"


def test_merge_rejects_low_similarity_ocr_noise() -> None:
    settings = SubtitleGenSettings(use_llm_merge=False)
    result = merge_asr_ocr(
        asr_lines=[SubtitleLine(index=1, start_ms=0, end_ms=1000, text="Get off me!")],
        ocr_records=[
            OCRCue(
                index=1,
                start_ms=0,
                end_ms=1000,
                sample_ms=500,
                asr_text="Get off me!",
                ocr_text="1 C BUD",
                confidence=0.9,
            )
        ],
        settings=settings,
        llm_client=None,
    )
    assert result.lines[0].text == "Get off me!"


def test_merge_adopts_single_token_fix_with_asr_style() -> None:
    settings = SubtitleGenSettings(use_llm_merge=False)
    result = merge_asr_ocr(
        asr_lines=[SubtitleLine(index=1, start_ms=0, end_ms=1000, text="Do your merced, old man.")],
        ocr_records=[
            OCRCue(
                index=1,
                start_ms=0,
                end_ms=1000,
                sample_ms=500,
                asr_text="Do your merced, old man.",
                ocr_text="do your mercy old man",
                confidence=1.0,
            )
        ],
        settings=settings,
        llm_client=None,
    )
    assert result.lines[0].text == "Do your mercy old man."
