from pathlib import Path

import pytest

from slicer.models import VideoMeta
from slicer.preprocess import PreprocessSettings, build_ffmpeg_command, preprocess_episode


def test_preprocess_command_normalizes_9x16_video() -> None:
    meta = VideoMeta(
        episode=1,
        path="in.mp4",
        duration_ms=1000,
        width=1080,
        height=1920,
        fps=30,
        aspect="9:16",
    )
    command = build_ffmpeg_command(
        source_path=Path("in.mp4"),
        output_path=Path("out.mp4"),
        source_meta=meta,
        settings=PreprocessSettings(),
    )
    joined = " ".join(command)
    assert "-c:v libx264" in joined
    assert "-crf 18" in joined
    assert "-preset slow" in joined
    assert "-c:a aac" in joined
    assert "fps=30" in joined
    assert "scale=720:1280" in joined
    assert "setsar=1" in joined


def test_preprocess_rebuilds_corrupt_existing_output_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "1.mp4"
    source.write_bytes(b"source")
    normalized = tmp_path / "normalized"
    normalized.mkdir()
    output = normalized / "ep01.mp4"
    output.write_bytes(b"partial")
    meta = VideoMeta(episode=1, path=str(source), duration_ms=1000, width=1080, height=1920, fps=30, aspect="9:16")
    output_probes = 0

    def fake_probe(path: Path, *, episode: int, ffprobe_path: str, **_kwargs):
        nonlocal output_probes
        if path == source:
            return meta
        output_probes += 1
        if output_probes == 1:
            raise RuntimeError("truncated mp4")
        return meta.model_copy(update={"path": str(path)})

    commands: list[list[str]] = []

    def fake_run(command: list[str], **_kwargs):
        commands.append(command)
        Path(command[-1]).write_bytes(b"complete")

    monkeypatch.setattr("slicer.preprocess.probe_video", fake_probe)
    monkeypatch.setattr("slicer.preprocess.run_ffmpeg", fake_run)

    result = preprocess_episode(
        episode=1,
        source_path=source,
        normalized_dir=normalized,
        settings=PreprocessSettings(),
    )

    assert output.read_bytes() == b"complete"
    assert commands[0][-1].endswith("ep01.part.mp4")
    assert not (normalized / "ep01.part.mp4").exists()
    assert result.output_path == output


def test_preprocess_cleans_temporary_output_after_ffmpeg_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "1.mp4"
    source.write_bytes(b"source")
    normalized = tmp_path / "normalized"
    meta = VideoMeta(episode=1, path=str(source), duration_ms=1000, width=1080, height=1920, fps=30, aspect="9:16")
    monkeypatch.setattr("slicer.preprocess.probe_video", lambda *args, **kwargs: meta)

    def fail_run(command: list[str], **_kwargs):
        Path(command[-1]).write_bytes(b"partial")
        raise RuntimeError("interrupted")

    monkeypatch.setattr("slicer.preprocess.run_ffmpeg", fail_run)

    with pytest.raises(RuntimeError, match="interrupted"):
        preprocess_episode(
            episode=1,
            source_path=source,
            normalized_dir=normalized,
            settings=PreprocessSettings(),
        )

    assert not (normalized / "ep01.mp4").exists()
    assert not (normalized / "ep01.part.mp4").exists()
