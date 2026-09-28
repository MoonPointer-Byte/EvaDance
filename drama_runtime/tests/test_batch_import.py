import threading
from pathlib import Path

import pytest

from slicer.models import EpisodeSubtitle, SubtitleLine
from web.backend.batch_import import (
    BatchImportError,
    FeishuBitableClient,
    _batch_project_task,
    _reconcile_batch_item,
    create_batch_job,
    discover_episode_videos,
    get_batch_job,
    parse_drama_ids,
    preview_batch_import,
    resolve_baidu_material_dir,
    resolve_episode_video_dir,
    resolve_positive_film_dir,
    run_batch_job,
)
from web.backend.services import (
    ProjectTaskLockedError,
    acquire_project_task_lock,
    create_project,
    get_project_tasks,
    release_project_task_lock,
)


class FakeFeishuClient:
    def __init__(self, records):
        self.records = records

    def find_drama(self, drama_id: str):
        return self.records.get(drama_id)


def _record(drama_id: str, resource_address: str, count: int = 2):
    return {
        "record_id": "record-one",
        "drama_id": drama_id,
        "asset_code": "ASSET001",
        "drama_name": "Demo Drama",
        "resource_address": resource_address,
        "episode_count": count,
        "language": "英语",
    }


def test_parse_drama_ids_deduplicates_and_accepts_common_separators() -> None:
    assert parse_drama_ids("22609, 22610\n22609；22611") == ["22609", "22610", "22611"]


def test_feishu_client_prefers_platform_stored_credentials(monkeypatch) -> None:
    monkeypatch.setenv("FEISHU_APP_ID", "cli_xxx")
    monkeypatch.setenv("FEISHU_APP_SECRET", "replace_me_xxx")
    monkeypatch.setattr(
        "web.backend.batch_import._stored_feishu_credentials",
        lambda: ("cli_1234567890abcdef", "1234567890abcdef1234567890abcdef"),
    )

    client = FeishuBitableClient.from_environment(Path("/does/not/exist"))

    assert client.app_id == "cli_1234567890abcdef"
    assert client.app_secret == "1234567890abcdef1234567890abcdef"


def test_feishu_client_allows_drama_specific_environment_override(monkeypatch) -> None:
    monkeypatch.setenv("DRAMA_FEISHU_APP_ID", "cli_abcdef1234567890")
    monkeypatch.setenv("DRAMA_FEISHU_APP_SECRET", "abcdef1234567890abcdef1234567890")
    monkeypatch.setattr(
        "web.backend.batch_import._stored_feishu_credentials",
        lambda: ("cli_1234567890abcdef", "1234567890abcdef1234567890abcdef"),
    )

    client = FeishuBitableClient.from_environment(Path("/does/not/exist"))

    assert client.app_id == "cli_abcdef1234567890"
    assert client.app_secret == "abcdef1234567890abcdef1234567890"


def test_feishu_client_rejects_placeholder_credentials(monkeypatch) -> None:
    monkeypatch.setenv("FEISHU_APP_ID", "cli_xxx")
    monkeypatch.setenv("FEISHU_APP_SECRET", "replace_me_xxx")
    monkeypatch.setattr("web.backend.batch_import._stored_feishu_credentials", lambda: ("", ""))

    with pytest.raises(BatchImportError, match="飞书应用凭据"):
        FeishuBitableClient.from_environment(Path("/does/not/exist"))


def test_discover_episode_accepts_number_prefix_with_title(tmp_path: Path) -> None:
    (tmp_path / "01 The Key Tag.mp4").write_bytes(b"one")
    (tmp_path / "02.mp4").write_bytes(b"two")

    assert [episode for episode, _ in discover_episode_videos(tmp_path)] == [1, 2]


def test_resolve_and_discover_positive_film_directory(tmp_path: Path) -> None:
    source = tmp_path / "海外发行" / "category" / "Drama_ASSET001" / "正片"
    source.mkdir(parents=True)
    (source / "2.mp4").write_bytes(b"two")
    (source / "1.mp4").write_bytes(b"one")
    (source / ".DS_Store").write_bytes(b"ignore")

    resolved = resolve_positive_film_dir(
        r"\\172.16.43.6\海外发行\category\Drama_ASSET001",
        volume_root=tmp_path,
    )

    assert resolved == source
    assert [episode for episode, _ in discover_episode_videos(resolved)] == [1, 2]


def test_resolve_baidu_material_by_asset_code_and_chengpian(tmp_path: Path) -> None:
    project = tmp_path / "海外发行" / "百度网盘物料" / "M9" / "HW202609101521英语项目"
    source = project / "成片"
    source.mkdir(parents=True)
    (source / "1.mp4").write_bytes(b"one")

    assert resolve_baidu_material_dir("HW202609101521", volume_root=tmp_path) == project
    assert resolve_episode_video_dir(project) == source


def test_preview_baidu_link_uses_asset_code_material_directory(tmp_path: Path) -> None:
    project = tmp_path / "海外发行" / "百度网盘物料" / "M8" / "AIGC202607150033英语项目"
    source = project / "正片"
    source.mkdir(parents=True)
    (source / "1.mp4").write_bytes(b"one")
    record = _record("25506", "https://pan.baidu.com/s/demo", count=1)
    record["asset_code"] = "AIGC202607150033"

    preview = preview_batch_import(
        "25506",
        outputs_root=tmp_path / "outputs",
        client=FakeFeishuClient({"25506": record}),
        volume_root=tmp_path,
    )

    assert preview["items"][0]["status"] == "ready"
    assert Path(preview["items"][0]["resource_dir"]) == project
    assert Path(preview["items"][0]["source_dir"]) == source


def test_preview_and_run_batch_import(tmp_path: Path) -> None:
    volume_root = tmp_path / "Volumes"
    source = volume_root / "海外发行" / "category" / "Drama_ASSET001" / "正片"
    source.mkdir(parents=True)
    (source / "1.mp4").write_bytes(b"episode-one")
    (source / "2.mp4").write_bytes(b"episode-two")
    subtitle_dir = source.parent / "字幕"
    subtitle_dir.mkdir()
    subtitle_text = "1\n00:00:00,000 --> 00:00:01,000\nHello\n"
    (subtitle_dir / "1.srt").write_text(subtitle_text, encoding="utf-8")
    (subtitle_dir / "2.srt").write_text(subtitle_text, encoding="utf-8")
    outputs = tmp_path / "outputs"
    inputs = tmp_path / "data" / "input"
    client = FakeFeishuClient(
        {"22609": _record("22609", r"\\172.16.43.6\海外发行\category\Drama_ASSET001")}
    )

    preview = preview_batch_import("22609", outputs_root=outputs, client=client, volume_root=volume_root)

    assert preview["summary"] == {"total": 1, "ready": 1, "duplicate": 0, "error": 0}
    assert preview["items"][0]["project_name"] == "22609-Demo Drama-ASSET001"
    assert preview["items"][0]["subtitle_mode"] == "import"
    job = create_batch_job(preview, outputs_root=outputs, created_by="tester")
    run_batch_job(job["id"], outputs_root=outputs, input_root=inputs)
    finished = get_batch_job(job["id"], outputs_root=outputs)

    assert finished["status"] == "completed"
    assert finished["results"][0]["video_count"] == 2
    project_id = finished["results"][0]["project_id"]
    assert (inputs / project_id / "1.mp4").read_bytes() == b"episode-one"
    assert (inputs / project_id / "2.mp4").read_bytes() == b"episode-two"
    assert (inputs / project_id / "1.srt").read_text(encoding="utf-8") == subtitle_text

    duplicate = preview_batch_import("22609", outputs_root=outputs, client=client, volume_root=volume_root)
    assert duplicate["items"][0]["status"] == "duplicate"


def test_episode_count_mismatch_requires_explicit_share_override(tmp_path: Path) -> None:
    volume_root = tmp_path / "Volumes"
    source = volume_root / "海外发行" / "Drama" / "正片"
    source.mkdir(parents=True)
    for episode in range(1, 4):
        (source / f"{episode}.mp4").write_bytes(b"video")
    client = FakeFeishuClient({"17126": _record("17126", r"\\172.16.43.6\海外发行\Drama", count=2)})

    blocked = preview_batch_import("17126", outputs_root=tmp_path / "outputs", client=client, volume_root=volume_root)

    assert blocked["items"][0]["status"] == "episode_count_mismatch"
    assert blocked["items"][0]["feishu_episode_count"] == 2
    assert blocked["items"][0]["video_count"] == 3
    assert blocked["summary"] == {"total": 1, "ready": 0, "duplicate": 0, "error": 1}

    allowed = preview_batch_import(
        "17126",
        outputs_root=tmp_path / "outputs",
        client=client,
        volume_root=volume_root,
        episode_count_overrides=["17126"],
    )

    assert allowed["items"][0]["status"] == "ready"
    assert allowed["items"][0]["episode_count_overridden"] is True
    assert allowed["summary"] == {"total": 1, "ready": 1, "duplicate": 0, "error": 0}


def test_incomplete_subtitles_trigger_generation(tmp_path: Path, monkeypatch) -> None:
    volume_root = tmp_path / "Volumes"
    source = volume_root / "海外发行" / "Drama" / "正片"
    source.mkdir(parents=True)
    (source / "1.mp4").write_bytes(b"one")
    (source / "2.mp4").write_bytes(b"two")
    subtitle_dir = source.parent / "字幕"
    subtitle_dir.mkdir()
    (subtitle_dir / "1.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
    client = FakeFeishuClient({"100": _record("100", r"\\172.16.43.6\海外发行\Drama")})
    outputs = tmp_path / "outputs"
    inputs = tmp_path / "inputs"
    preview = preview_batch_import("100", outputs_root=outputs, client=client, volume_root=volume_root)
    calls = []

    def fake_generate(**kwargs) -> None:
        project_id = kwargs["project_id"]
        input_dir = inputs / project_id
        assert (input_dir / "1.srt").is_file()
        assert not (input_dir / "2.srt").exists()
        calls.append([episode for episode in (1, 2) if not (input_dir / f"{episode}.srt").exists()])
        for episode in (1, 2):
            ep_name = f"ep{episode:02d}"
            target = outputs / project_id / "episode_subtitles" / ep_name
            target.mkdir(parents=True, exist_ok=True)
            (target / f"{ep_name}.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\nGenerated\n",
                encoding="utf-8",
            )
            (target / f"{ep_name}.json").write_text(
                EpisodeSubtitle(
                    episode=episode,
                    lines=[SubtitleLine(index=1, start_ms=0, end_ms=1000, text="Generated")],
                    subtitle_missing=False,
                    subtitle_source="original" if episode == 1 else "asr_ocr_merged",
                ).model_dump_json(),
                encoding="utf-8",
            )

    monkeypatch.setattr("web.backend.batch_import.run_subtitle_job", fake_generate)

    assert preview["items"][0]["subtitle_mode"] == "generate"
    job = create_batch_job(preview, outputs_root=outputs)
    run_batch_job(job["id"], outputs_root=outputs, input_root=inputs)
    finished = get_batch_job(job["id"], outputs_root=outputs)

    assert calls == [[2]]
    assert finished["results"][0]["subtitle_status"] == "generated"
    assert finished["results"][0]["uploaded_subtitle_count"] == 1
    assert finished["results"][0]["validation_status"] == "passed"
    assert [path.name for path in inputs.rglob("*.srt")] == ["1.srt"]


def test_final_reconciliation_recopies_only_missing_media_and_subtitles(tmp_path: Path) -> None:
    source = tmp_path / "share" / "Drama" / "正片"
    subtitle_source = source.parent / "字幕"
    source.mkdir(parents=True)
    subtitle_source.mkdir()
    for episode in (1, 2):
        (source / f"{episode}.mp4").write_bytes(f"video-{episode}".encode())
        (subtitle_source / f"{episode}.srt").write_text(
            f"1\n00:00:00,000 --> 00:00:01,000\nEpisode {episode}\n",
            encoding="utf-8",
        )
    input_root = tmp_path / "inputs"
    input_dir = input_root / "demo"
    input_dir.mkdir(parents=True)
    (input_dir / "1.mp4").write_bytes(b"video-1")
    (input_dir / "1.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nEpisode 1\n",
        encoding="utf-8",
    )

    result = _reconcile_batch_item(
        item={"source_dir": str(source), "resource_dir": str(source.parent)},
        result={"project_id": "demo"},
        outputs_root=tmp_path / "outputs",
        input_root=input_root,
    )

    assert result["validation_status"] == "repaired"
    assert result["validation"]["repaired_video_episodes"] == [2]
    assert result["validation"]["repaired_subtitle_episodes"] == [2]
    assert (input_dir / "2.mp4").read_bytes() == b"video-2"
    assert "Episode 2" in (input_dir / "2.srt").read_text(encoding="utf-8")


def test_batch_project_task_cannot_overlap_manual_project_task(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    inputs = tmp_path / "inputs"
    project = create_project(name="Concurrent", outputs_root=outputs, input_root=inputs)
    entered = threading.Event()
    release = threading.Event()
    errors: list[BaseException] = []

    def run_batch() -> None:
        try:
            with _batch_project_task(project_id=project["id"], outputs_root=outputs):
                entered.set()
                if not release.wait(timeout=5):
                    raise TimeoutError("test did not release batch task")
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=run_batch)
    worker.start()
    assert entered.wait(timeout=5)
    with pytest.raises(ProjectTaskLockedError):
        acquire_project_task_lock(
            project_id=project["id"],
            stage="subtitle",
            outputs_root=outputs,
        )
    release.set()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert errors == []
    assert not (outputs / project["id"] / "task.lock").exists()


def test_batch_project_task_releases_lock_and_records_failure(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    inputs = tmp_path / "inputs"
    project = create_project(name="Failure cleanup", outputs_root=outputs, input_root=inputs)

    with pytest.raises(RuntimeError, match="batch failure"):
        with _batch_project_task(project_id=project["id"], outputs_root=outputs):
            assert (outputs / project["id"] / "task.lock").exists()
            raise RuntimeError("batch failure")

    assert not (outputs / project["id"] / "task.lock").exists()
    history = get_project_tasks(project["id"], outputs)["history"]
    assert history[0]["stage"] == "batch_import"
    assert history[0]["status"] == "failed"
    assert history[0]["error"] == "batch failure"
