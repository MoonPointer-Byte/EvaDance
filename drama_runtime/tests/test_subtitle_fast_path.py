from __future__ import annotations

from pathlib import Path

from web.backend import tasks


def test_subtitle_only_job_uses_uploaded_video_without_preprocessing(tmp_path: Path, monkeypatch) -> None:
    input_root = tmp_path / "data" / "input"
    outputs_root = tmp_path / "outputs"
    input_dir = input_root / "demo"
    project_dir = outputs_root / "demo"
    input_dir.mkdir(parents=True)
    project_dir.mkdir(parents=True)
    (input_dir / "1.mp4").write_bytes(b"video")
    calls: list[Path] = []

    monkeypatch.setattr(
        tasks,
        "_run_preprocess_stage",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("subtitle-only job must not transcode")),
    )
    monkeypatch.setattr(tasks, "_raise_if_paused", lambda *args, **kwargs: None)
    monkeypatch.setattr(tasks, "_run_subtitle_stage", lambda **kwargs: calls.append(kwargs["video_dir"]))

    tasks.run_subtitle_job(project_id="demo", input_root=input_root, outputs_root=outputs_root)

    assert calls == [input_dir]


def test_subtitle_only_job_reuses_existing_normalized_video(tmp_path: Path, monkeypatch) -> None:
    input_root = tmp_path / "data" / "input"
    outputs_root = tmp_path / "outputs"
    normalized = outputs_root / "demo" / "preprocess" / "normalized"
    (input_root / "demo").mkdir(parents=True)
    normalized.mkdir(parents=True)
    (normalized / "video_meta.json").write_text("{}", encoding="utf-8")
    calls: list[Path] = []

    monkeypatch.setattr(tasks, "_raise_if_paused", lambda *args, **kwargs: None)
    monkeypatch.setattr(tasks, "_run_subtitle_stage", lambda **kwargs: calls.append(kwargs["video_dir"]))

    tasks.run_subtitle_job(project_id="demo", input_root=input_root, outputs_root=outputs_root)

    assert calls == [normalized]
