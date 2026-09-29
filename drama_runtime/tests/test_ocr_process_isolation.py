from __future__ import annotations

import json
import multiprocessing
import os
import threading
import time
from pathlib import Path

import pytest

from slicer.atomic_io import atomic_write_json
from slicer.models import EpisodeSubtitle, SubtitleLine, VideoMeta
from slicer.subtitle_gen import pipeline as pipeline_module
from slicer.subtitle_gen.ocr_process import (
    OCRExecutionTimeout,
    OCRProcessCrashed,
    OCRProcessService,
    OCRQueueTimeout,
)
from slicer.subtitle_gen.settings import SubtitleGenSettings, load_settings
from slicer.subtitle_gen.srt_utils import write_srt
from web.backend import job_execution, services, tasks
from web.backend.job_store import JobStore
from web.backend.worker import Worker


def _test_ocr_process(connection) -> None:
    while True:
        message = connection.recv()
        if message.get("action") == "stop":
            return
        path = Path(message["image_path"])
        if path.name.startswith("hang"):
            time.sleep(30)
            continue
        if path.name.startswith("crash"):
            os._exit(17)
        if path.name.startswith("slow"):
            time.sleep(0.25)
        connection.send(
            {
                "request_id": message["request_id"],
                "ok": True,
                "text": f"{os.getpid()}:{path.stem}",
                "confidence": 0.91,
            }
        )


def _wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _service() -> OCRProcessService:
    return OCRProcessService(
        process_target=_test_ocr_process,
        mp_context=multiprocessing.get_context("spawn"),
    )


def test_two_ocr_jobs_are_serialized_and_expose_waiting_state(tmp_path: Path) -> None:
    service = _service()
    results: dict[str, tuple[str, float]] = {}

    def call(name: str) -> None:
        results[name] = service.recognize(
            lang="en",
            image_path=tmp_path / name,
            execution_timeout_sec=2,
            queue_timeout_sec=2,
        )

    first = threading.Thread(target=call, args=("slow-first.png",))
    second = threading.Thread(target=call, args=("second.png",))
    try:
        first.start()
        _wait_for(lambda: service.snapshot()["state"] == "ocr_processing")
        first_pid = service.snapshot()["process_pid"]
        second.start()
        _wait_for(lambda: service.snapshot()["waiting_count"] == 1)
        assert service.snapshot()["process_pid"] == first_pid
        first.join(5)
        second.join(5)
        assert not first.is_alive() and not second.is_alive()
        assert results["slow-first.png"][0].startswith(f"{first_pid}:")
        assert results["second.png"][0].startswith(f"{first_pid}:")
        assert results["second.png"][1] == pytest.approx(0.91)
    finally:
        service.close()


def test_hard_timeout_kills_process_and_next_request_rebuilds_it(tmp_path: Path) -> None:
    service = _service()
    error: list[BaseException] = []

    def hang() -> None:
        try:
            service.recognize(
                lang="en",
                image_path=tmp_path / "hang.png",
                execution_timeout_sec=0.2,
                queue_timeout_sec=1,
            )
        except BaseException as exc:
            error.append(exc)

    thread = threading.Thread(target=hang)
    try:
        thread.start()
        _wait_for(lambda: service.snapshot()["process_pid"] is not None)
        hung_pid = int(service.snapshot()["process_pid"])
        thread.join(5)
        assert not thread.is_alive()
        assert isinstance(error[0], OCRExecutionTimeout)
        assert not _alive(hung_pid)
        assert service.snapshot()["process_pid"] is None

        text, confidence = service.recognize(
            lang="en",
            image_path=tmp_path / "recovered.png",
            execution_timeout_sec=2,
            queue_timeout_sec=1,
        )
        rebuilt_pid = int(text.split(":", 1)[0])
        assert rebuilt_pid != hung_pid
        assert confidence == pytest.approx(0.91)
        assert service.snapshot()["process_generation"] == 2
    finally:
        service.close()


def test_queue_timeout_is_separate_from_execution_timeout(tmp_path: Path) -> None:
    service = _service()
    first_result: list[tuple[str, float]] = []
    first = threading.Thread(
        target=lambda: first_result.append(
            service.recognize(
                lang="en",
                image_path=tmp_path / "slow-owner.png",
                execution_timeout_sec=2,
                queue_timeout_sec=1,
            )
        )
    )
    try:
        first.start()
        _wait_for(lambda: service.snapshot()["state"] == "ocr_processing")
        with pytest.raises(OCRQueueTimeout, match="waiting"):
            service.recognize(
                lang="en",
                image_path=tmp_path / "never-runs.png",
                execution_timeout_sec=2,
                queue_timeout_sec=0.05,
            )
        first.join(5)
        assert first_result
    finally:
        service.close()


def test_closing_service_kills_an_active_hung_process(tmp_path: Path) -> None:
    service = _service()
    errors: list[BaseException] = []
    thread = threading.Thread(
        target=lambda: _capture_error(
            errors,
            lambda: service.recognize(
                lang="en",
                image_path=tmp_path / "hang-close.png",
                execution_timeout_sec=30,
                queue_timeout_sec=1,
            ),
        )
    )
    thread.start()
    _wait_for(lambda: service.snapshot()["process_pid"] is not None)
    pid = int(service.snapshot()["process_pid"])
    started = time.monotonic()
    service.close()
    thread.join(5)
    assert time.monotonic() - started < 5
    assert not thread.is_alive()
    assert not _alive(pid)
    assert isinstance(errors[0], OCRProcessCrashed)


def _capture_error(errors: list[BaseException], call) -> None:
    try:
        call()
    except BaseException as exc:
        errors.append(exc)


def test_crashed_ocr_process_is_retryable_and_rebuilt(tmp_path: Path) -> None:
    service = _service()
    try:
        with pytest.raises(OCRProcessCrashed):
            service.recognize(
                lang="en",
                image_path=tmp_path / "crash.png",
                execution_timeout_sec=2,
                queue_timeout_sec=1,
            )
        assert service.snapshot()["process_pid"] is None
        assert job_execution.is_retryable(OCRProcessCrashed("native crash"))
        text, confidence = service.recognize(
            lang="en",
            image_path=tmp_path / "after-crash.png",
            execution_timeout_sec=2,
            queue_timeout_sec=1,
        )
        assert text.endswith(":after-crash")
        assert confidence == pytest.approx(0.91)
        assert service.snapshot()["process_generation"] == 2
    finally:
        service.close()


def test_ocr_hang_does_not_stop_worker_heartbeat_or_expire_lease(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "auth" / "users.db")
    outputs, inputs = tmp_path / "outputs", tmp_path / "data" / "input"
    project_id = services.create_project(
        name="ocr-heartbeat",
        outputs_root=outputs,
        input_root=inputs,
    )["id"]
    job = store.submit(
        "subtitle",
        [{"project_id": project_id, "stage": "subtitle", "options": {}}],
    )
    service = _service()
    entered = threading.Event()

    def handler(*_args) -> None:
        entered.set()
        service.recognize(
            lang="en",
            image_path=tmp_path / "hang-heartbeat.png",
            execution_timeout_sec=0.5,
            queue_timeout_sec=1,
        )

    worker = Worker(
        store,
        outputs_root=outputs,
        input_root=inputs,
        handler=handler,
        ttl=0.2,
        heartbeat=0.03,
    )
    thread = threading.Thread(target=worker.run)
    try:
        thread.start()
        assert entered.wait(5)
        first_heartbeat = store.get(job["id"])["items"][0]["heartbeat_at"]
        _wait_for(
            lambda: store.get(job["id"])["items"][0]["heartbeat_at"] > first_heartbeat,
            timeout=1,
        )
        with store.connection() as connection:
            lease = connection.execute(
                "SELECT expires_at FROM project_leases WHERE project_id=?",
                (project_id,),
            ).fetchone()
        assert lease is not None and lease[0] > time.time()
        _wait_for(lambda: store.get(job["id"])["status"] == "retry_wait", timeout=3)
        item = store.get(job["id"])["items"][0]
        assert item["error_code"] == "OCRExecutionTimeout"
        assert item["retry_count"] == 1
    finally:
        worker.stop_event.set()
        thread.join(5)
        service.close()
    assert not thread.is_alive()


def _write_episode(root: Path, episode: int) -> None:
    lines = [SubtitleLine(index=1, start_ms=0, end_ms=1000, text=f"episode {episode}")]
    folder = root / f"ep{episode:02d}"
    write_srt(lines, folder / f"ep{episode:02d}.srt")
    atomic_write_json(
        folder / f"ep{episode:02d}.json",
        EpisodeSubtitle(
            episode=episode,
            lines=lines,
            subtitle_missing=False,
            subtitle_source="original",
        ).model_dump(),
    )


def test_ocr_timeout_retries_and_resume_skips_completed_episodes(tmp_path: Path, monkeypatch) -> None:
    store = JobStore(tmp_path / "auth" / "users.db")
    outputs, inputs = tmp_path / "outputs", tmp_path / "data" / "input"
    project_id = services.create_project(
        name="ocr-resume",
        outputs_root=outputs,
        input_root=inputs,
    )["id"]
    for episode in range(1, 21):
        (inputs / project_id / f"{episode}.mp4").write_bytes(b"video")
        if episode <= 10:
            _write_episode(outputs / project_id / "episode_subtitles", episode)
    completed = outputs / project_id / "episode_subtitles"
    before = {path: path.stat().st_mtime_ns for path in completed.rglob("*") if path.is_file()}
    attempted: list[int] = []
    timed_out = False

    class Pipeline:
        def __init__(self, **kwargs) -> None:
            self.output = kwargs["output_root"]

        def process_video(self, *, episode: int, **_kwargs):
            nonlocal timed_out
            attempted.append(episode)
            if episode == 11 and not timed_out:
                timed_out = True
                raise OCRExecutionTimeout("isolated PaddleOCR timed out")
            _write_episode(self.output, episode)
            return object()

    monkeypatch.setattr(tasks, "SubtitlePipeline", Pipeline)
    monkeypatch.setattr(tasks, "_write_generated_subtitle_summary", lambda *_a, **_k: None)
    job = store.submit(
        "subtitle",
        [{"project_id": project_id, "stage": "subtitle", "options": {}}],
    )
    worker = Worker(store, outputs_root=outputs, input_root=inputs)
    worker.acquire()
    try:
        worker.execute(worker.tick())
        first = store.get(job["id"])
        assert first["status"] == "retry_wait"
        assert first["items"][0]["error_code"] == "OCRExecutionTimeout"
        resumed = store.claim(worker.id, now=time.time() + 11)
        assert resumed is not None and resumed["attempt"] == 2
        worker.execute(resumed)
        assert store.get(job["id"])["status"] == "completed"
    finally:
        worker.close()

    assert attempted == [11, *range(11, 21)]
    assert all(path.stat().st_mtime_ns == stamp for path, stamp in before.items())
    assert job_execution.validate_subtitles(project_id, inputs, outputs)["subtitle_count"] == 20
    state = json.loads((outputs / project_id / "state.json").read_text())
    assert state["status"] == "completed"


def test_ocr_timeout_is_retryable_without_treating_config_errors_as_retryable() -> None:
    assert job_execution.is_retryable(OCRExecutionTimeout("hung"))
    assert not job_execution.is_retryable(ValueError("bad OCR configuration"))


@pytest.mark.parametrize("failure_point", ["timing", "records"])
def test_pipeline_does_not_swallow_retryable_ocr_failure(
    tmp_path: Path,
    monkeypatch,
    failure_point: str,
) -> None:
    lines = [SubtitleLine(index=1, start_ms=0, end_ms=1000, text="hello")]
    meta = VideoMeta(
        episode=1,
        path=str(tmp_path / "1.mp4"),
        duration_ms=1000,
        width=720,
        height=1280,
        fps=30.0,
        aspect="9:16",
    )
    monkeypatch.setattr(pipeline_module, "probe_video", lambda *_a, **_k: meta)
    monkeypatch.setattr(
        pipeline_module,
        "extract_audio_16k",
        lambda _video, output, **_kwargs: output.write_bytes(b"audio"),
    )
    monkeypatch.setattr(pipeline_module, "transcribe_audio", lambda *_a, **_k: (lines, "fake"))
    if failure_point == "timing":
        monkeypatch.setattr(
            pipeline_module,
            "refine_timings_with_ocr",
            lambda **_kwargs: (_ for _ in ()).throw(OCRExecutionTimeout("timing hung")),
        )
    else:
        monkeypatch.setattr(pipeline_module, "refine_timings_with_ocr", lambda **_kwargs: (lines, []))
        monkeypatch.setattr(
            pipeline_module,
            "run_ocr_for_lines",
            lambda **_kwargs: (_ for _ in ()).throw(OCRExecutionTimeout("recognition hung")),
        )
    pipeline = pipeline_module.SubtitlePipeline(
        settings=SubtitleGenSettings(use_llm_merge=False),
        work_root=tmp_path / "work",
        output_root=tmp_path / "output",
    )
    with pytest.raises(OCRExecutionTimeout):
        pipeline.process_video(episode=1, video_path=tmp_path / "1.mp4")


def test_ocr_execution_and_queue_timeouts_are_independently_configurable(tmp_path: Path) -> None:
    defaults = SubtitleGenSettings()
    assert defaults.ocr_execution_timeout_sec == 120
    assert defaults.ocr_queue_timeout_sec == 300
    path = tmp_path / "settings.yaml"
    path.write_text(
        "subtitle_gen:\n  ocr_execution_timeout_sec: 45\n  ocr_queue_timeout_sec: 600\n",
        encoding="utf-8",
    )
    configured = load_settings(path)
    assert configured.ocr_execution_timeout_sec == 45
    assert configured.ocr_queue_timeout_sec == 600
