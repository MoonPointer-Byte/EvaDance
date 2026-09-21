from __future__ import annotations

import re
from pathlib import Path

from slicer.models import SubtitleLine


_TIME_RE = re.compile(
    r"(?P<h>\d{2}):(?P<m>\d{2}):(?P<s>\d{2}),(?P<ms>\d{3})"
)


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\ufeff", " ")).strip()


def srt_time_to_ms(value: str) -> int:
    match = _TIME_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"Invalid SRT time: {value}")
    h = int(match.group("h"))
    m = int(match.group("m"))
    s = int(match.group("s"))
    ms = int(match.group("ms"))
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def ms_to_srt_time(ms: int) -> str:
    ms = max(0, int(ms))
    hours, remainder = divmod(ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def parse_srt(path: Path) -> list[SubtitleLine]:
    text = path.read_text(encoding="utf-8-sig")
    blocks = re.split(r"\n\s*\n", text.strip())
    lines: list[SubtitleLine] = []
    for block in blocks:
        raw = [part.rstrip("\r") for part in block.splitlines() if part.strip()]
        if len(raw) < 2:
            continue
        try:
            index = int(raw[0].strip())
            time_line = raw[1]
            text_lines = raw[2:]
        except ValueError:
            index = len(lines) + 1
            time_line = raw[0]
            text_lines = raw[1:]
        if "-->" not in time_line:
            continue
        start_raw, end_raw = [part.strip().split(" ")[0] for part in time_line.split("-->", 1)]
        lines.append(
            SubtitleLine(
                index=index,
                start_ms=srt_time_to_ms(start_raw),
                end_ms=srt_time_to_ms(end_raw),
                text=normalize_text(" ".join(text_lines)),
            )
        )
    return reindex_lines(lines)


def reindex_lines(lines: list[SubtitleLine]) -> list[SubtitleLine]:
    return [
        SubtitleLine(index=i, start_ms=line.start_ms, end_ms=line.end_ms, text=line.text)
        for i, line in enumerate(lines, start=1)
    ]


def write_srt(lines: list[SubtitleLine], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    chunks: list[str] = []
    for i, line in enumerate(lines, start=1):
        chunks.append(
            "\n".join(
                [
                    str(i),
                    f"{ms_to_srt_time(line.start_ms)} --> {ms_to_srt_time(line.end_ms)}",
                    line.text.strip(),
                ]
            )
        )
    path.write_text("\n\n".join(chunks) + "\n", encoding="utf-8")
