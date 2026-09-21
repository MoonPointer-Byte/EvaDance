from pathlib import Path

import pytest

from slicer.poster_frame import PosterFrameSettings, detect_poster_frame_segment


def test_detect_poster_frame_segment_on_synthetic_intro(tmp_path: Path) -> None:
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    video_path = tmp_path / "ep01.mp4"
    writer = cv2.VideoWriter(
        str(video_path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        10,
        (160, 90),
    )
    for _ in range(10):
        writer.write(np.zeros((90, 160, 3), dtype=np.uint8))
    for _ in range(10):
        writer.write(np.full((90, 160, 3), 255, dtype=np.uint8))
    writer.release()

    segment = detect_poster_frame_segment(
        episode=1,
        video_path=video_path,
        settings=PosterFrameSettings(
            scan_ms=2000,
            sample_fps=5,
            static_diff_threshold=2.5,
            jump_diff_threshold=8.0,
            min_static_ms=500,
            ocr_verify=False,
        ),
        samples_dir=tmp_path,
    )
    assert segment.should_skip
    assert segment.end_ms >= 800
    assert segment.jump_diff >= 8


def test_detect_single_frame_title_card_with_ocr_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    video_path = tmp_path / "ep01.mp4"
    writer = cv2.VideoWriter(
        str(video_path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        30,
        (160, 90),
    )
    writer.write(np.zeros((90, 160, 3), dtype=np.uint8))
    for _ in range(29):
        writer.write(np.full((90, 160, 3), 255, dtype=np.uint8))
    writer.release()

    monkeypatch.setattr(
        "slicer.poster_frame._ocr_image",
        lambda _path: "The Shadow Queen The Tyrant's Lethal Love EP1",
    )

    segment = detect_poster_frame_segment(
        episode=1,
        video_path=video_path,
        settings=PosterFrameSettings(
            scan_ms=1000,
            sample_fps=10,
            static_diff_threshold=2.5,
            jump_diff_threshold=8.0,
            min_static_ms=500,
            ocr_verify=True,
            title_keywords=["shadow", "queen", "tyrant", "lethal", "love"],
            title_min_keyword_matches=2,
        ),
        samples_dir=tmp_path,
    )
    assert segment.should_skip
    assert 1 <= segment.end_ms <= 100
    assert segment.title_match
    assert "ultra_short_title_card" in segment.risk_flags
