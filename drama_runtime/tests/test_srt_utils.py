from pathlib import Path

from slicer.models import SubtitleLine
from slicer.subtitle_gen.srt_utils import parse_srt, write_srt


def test_srt_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "sample.srt"
    lines = [SubtitleLine(index=1, start_ms=1234, end_ms=2500, text="Hello there.")]
    write_srt(lines, path)
    parsed = parse_srt(path)
    assert parsed == lines
