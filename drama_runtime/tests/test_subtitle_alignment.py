from pathlib import Path

from slicer.models import SubtitleLine, VideoMeta
from slicer.subtitle_alignment import validate_srt_ocr_alignment
from slicer.subtitle_gen.ocr import OCRError
from slicer.subtitle_gen.settings import SubtitleGenSettings


def _lines() -> list[SubtitleLine]:
    return [
        SubtitleLine(index=1, start_ms=0, end_ms=1000, text="Where is my father?"),
        SubtitleLine(index=2, start_ms=2000, end_ms=3000, text="I will protect you."),
        SubtitleLine(index=3, start_ms=4000, end_ms=5000, text="Daddy's Little Assassin."),
    ]


def _patch_ocr_runtime(monkeypatch, outputs: list[tuple[str, float]]) -> None:
    monkeypatch.setattr(
        "slicer.subtitle_alignment.probe_video",
        lambda path, *, episode, ffprobe_path, **_kwargs: VideoMeta(
            episode=episode,
            path=str(path),
            duration_ms=6000,
            width=720,
            height=1280,
            fps=30.0,
            aspect="9:16",
        ),
    )

    def fake_extract(video_path: Path, output_path: Path, sample_ms: int, *, ffmpeg_path: str, **_kwargs) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text("frame", encoding="utf-8")

    def fake_crop(frame_path: Path, crop_path: Path, *, meta: VideoMeta, settings: SubtitleGenSettings) -> None:
        crop_path.parent.mkdir(parents=True, exist_ok=True)
        crop_path.write_text("crop", encoding="utf-8")

    class FakeRunner:
        def __init__(self, *, lang: str) -> None:
            self._outputs = iter(outputs)

        def recognize(self, image_path: Path) -> tuple[str, float]:
            return next(self._outputs)

    monkeypatch.setattr("slicer.subtitle_alignment._extract_frame", fake_extract)
    monkeypatch.setattr("slicer.subtitle_alignment._crop_and_preprocess", fake_crop)
    monkeypatch.setattr("slicer.subtitle_alignment.PaddleOCRRunner", FakeRunner)


def test_validate_srt_ocr_alignment_passes_matching_samples(tmp_path: Path, monkeypatch) -> None:
    _patch_ocr_runtime(
        monkeypatch,
        [
            ("Where is my father?", 0.92),
            ("I will protect you.", 0.9),
            ("Daddy's Little Assassin.", 0.95),
        ],
    )

    report = validate_srt_ocr_alignment(
        episode=1,
        video_path=tmp_path / "ep01.mp4",
        srt_lines=_lines(),
        settings=SubtitleGenSettings(srt_ocr_align_sample_count=3),
        work_dir=tmp_path / "work",
    )

    assert report.status == "pass"
    assert report.sampled_count == 3
    assert report.readable_ocr_count == 3
    assert report.avg_similarity > 0.9


def test_validate_srt_ocr_alignment_fails_low_similarity(tmp_path: Path, monkeypatch) -> None:
    _patch_ocr_runtime(
        monkeypatch,
        [
            ("Red blue yellow.", 0.91),
            ("Green purple black.", 0.88),
            ("Window mountain river.", 0.93),
        ],
    )

    report = validate_srt_ocr_alignment(
        episode=1,
        video_path=tmp_path / "ep01.mp4",
        srt_lines=_lines(),
        settings=SubtitleGenSettings(srt_ocr_align_sample_count=3),
        work_dir=tmp_path / "work",
    )

    assert report.status == "fail"
    assert report.should_regenerate is True
    assert report.low_similarity_count == 3
    assert "subtitle_offset_warning" in " ".join(report.notes)


def test_validate_srt_ocr_alignment_is_unchecked_when_ocr_unavailable(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "slicer.subtitle_alignment.probe_video",
        lambda path, *, episode, ffprobe_path, **_kwargs: VideoMeta(
            episode=episode,
            path=str(path),
            duration_ms=6000,
            width=720,
            height=1280,
            fps=30.0,
            aspect="9:16",
        ),
    )

    def raise_ocr(*args, **kwargs):
        raise OCRError("PaddleOCR is not installed")

    monkeypatch.setattr("slicer.subtitle_alignment.PaddleOCRRunner", raise_ocr)

    report = validate_srt_ocr_alignment(
        episode=1,
        video_path=tmp_path / "ep01.mp4",
        srt_lines=_lines(),
        settings=SubtitleGenSettings(),
        work_dir=tmp_path / "work",
    )

    assert report.status == "unchecked"
    assert report.sampled_count == 0
    assert "OCR" in report.notes[0]
