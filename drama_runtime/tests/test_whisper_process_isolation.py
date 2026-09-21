from __future__ import annotations

import json
import multiprocessing
import os
import threading
import time
from pathlib import Path

import pytest

from slicer.atomic_io import atomic_write_json
from slicer.models import EpisodeSubtitle, SubtitleLine
from slicer.subtitle_gen import asr, whisper_process
from slicer.subtitle_gen.settings import SubtitleGenSettings, load_settings
from slicer.subtitle_gen.srt_utils import write_srt
from slicer.subtitle_gen.whisper_process import (
    RetryableWhisperTimeout,
    WhisperProcessCrashed,
    WhisperProcessService,
    WhisperQueueTimeout,
)
from web.backend import job_execution, services, tasks
from web.backend.job_store import JobStore
from web.backend.worker import Worker


def _test_whisper_process(connection) -> None:
    """Simulate hangs both before and during lazy segment iteration."""
    model_load_count = 1
    while True:
        message = connection.recv()
        if message.get("action") == "stop":
            return
        path = Path(message["audio_path"])
        if path.name.startswith("crash"):
            os._exit(19)
        if path.name.startswith("hang-transcribe"):
            time.sleep(30)
        if path.name.startswith("slow"):
            time.sleep(0.25)

        def segments():
            if path.name.startswith("hang-segments"):
                time.sleep(30)
            yield {
                "index": 1,
                "start_ms": 0,
                "end_ms": 1000,
                "text": f"{os.getpid()}:{model_load_count}:{path.stem}",
            }

        # Exhausting this iterator represents faster-whisper's lazy inference.
        lines = list(segments())
        connection.send(
            {
                "request_id": message["request_id"],
                "ok": True,
                "lines": lines,
            }
        )


def _service() -> WhisperProcessService:
    return WhisperProcessService(
        process_target=_test_whisper_process,
        mp_context=multiprocessing.get_context("spawn"),
    )


def _call(service: WhisperProcessService, path: Path, *, execution=2, queue=2):
    return service.transcribe(
        audio_path=path,
        model_name="large-v3-turbo",
        device="cpu",
        compute_type="int8",
        download_root=None,
        language="en",
        use_vad=True,
        execution_timeout_sec=execution,
        queue_timeout_sec=queue,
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


def _capture_error(target, errors: list[BaseException]) -> None:
    try:
        target()
    except BaseException as exc:
        errors.append(exc)


def test_two_jobs_share_one_whisper_process_and_only_one_infers(tmp_path: Path) -> None:
    service = _service()
    results: dict[str, list[dict[str, object]]] = {}
    first = threading.Thread(target=lambda: results.setdefault("first", _call(service, tmp_path / "slow-first.wav")))
    second = threading.Thread(target=lambda: results.setdefault("second", _call(service, tmp_path / "second.wav")))
    try:
        first.start()
        _wait_for(lambda: service.snapshot()["state"] == "whisper_processing")
        pid = service.snapshot()["process_pid"]
        second.start()
        _wait_for(lambda: service.snapshot()["waiting_count"] == 1)
        assert service.snapshot()["process_pid"] == pid
        first.join(5)
        second.join(5)
        assert not first.is_alive() and not second.is_alive()
        assert results["first"][0]["text"].startswith(f"{pid}:1:")
        assert results["second"][0]["text"].startswith(f"{pid}:1:")
    finally:
        service.close()


def test_waiting_requests_are_fifo(tmp_path: Path) -> None:
    service = _service()
    completed: list[str] = []
    threads = []
    try:
        for name in ("slow-one.wav", "two.wav", "three.wav"):
            thread = threading.Thread(
                target=lambda value=name: completed.append(str(_call(service, tmp_path / value)[0]["text"]).split(":")[-1])
            )
            threads.append(thread)
            thread.start()
            if name == "slow-one.wav":
                _wait_for(lambda: service.snapshot()["state"] == "whisper_processing")
            else:
                _wait_for(lambda: service.snapshot()["waiting_count"] == len(threads) - 1)
        for thread in threads:
            thread.join(5)
        assert completed == ["slow-one", "two", "three"]
    finally:
        service.close()


def test_hard_timeout_covers_model_transcribe_call(tmp_path: Path) -> None:
    service = _service()
    try:
        with pytest.raises(RetryableWhisperTimeout):
            _call(service, tmp_path / "hang-transcribe.wav", execution=0.2)
    finally:
        service.close()


def test_hard_timeout_covers_lazy_segment_iteration(tmp_path: Path) -> None:
    service = _service()
    try:
        with pytest.raises(RetryableWhisperTimeout):
            _call(service, tmp_path / "hang-segments.wav", execution=0.2)
    finally:
        service.close()


def test_timeout_really_kills_hung_process(tmp_path: Path) -> None:
    service = _service()
    errors: list[BaseException] = []
    thread = threading.Thread(
        target=lambda: _capture_error(lambda: _call(service, tmp_path / "hang-transcribe-kill.wav", execution=0.2), errors)
    )
    try:
        thread.start()
        _wait_for(lambda: service.snapshot()["process_pid"] is not None)
        pid = int(service.snapshot()["process_pid"])
        thread.join(5)
        assert isinstance(errors[0], RetryableWhisperTimeout)
        assert not _alive(pid)
        assert service.snapshot()["process_pid"] is None
    finally:
        service.close()


def test_next_request_rebuilds_process_after_timeout(tmp_path: Path) -> None:
    service = _service()
    try:
        with pytest.raises(RetryableWhisperTimeout):
            _call(service, tmp_path / "hang-transcribe-rebuild.wav", execution=0.2)
        first_generation = service.snapshot()["process_generation"]
        lines = _call(service, tmp_path / "recovered.wav")
        assert lines[0]["text"].endswith(":recovered")
        assert service.snapshot()["process_generation"] == first_generation + 1
    finally:
        service.close()


def test_model_process_stays_resident_across_episodes(tmp_path: Path) -> None:
    service = _service()
    try:
        one = _call(service, tmp_path / "one.wav")
        pid = service.snapshot()["process_pid"]
        two = _call(service, tmp_path / "two.wav")
        assert service.snapshot()["process_pid"] == pid
        assert service.snapshot()["process_generation"] == 1
        assert one[0]["text"].startswith(f"{pid}:1:")
        assert two[0]["text"].startswith(f"{pid}:1:")
    finally:
        service.close()


def test_queue_timeout_is_not_inference_timeout(tmp_path: Path) -> None:
    service = _service()
    owner = threading.Thread(target=lambda: _call(service, tmp_path / "slow-owner.wav"))
    try:
        owner.start()
        _wait_for(lambda: service.snapshot()["state"] == "whisper_processing")
        with pytest.raises(WhisperQueueTimeout, match="waiting"):
            _call(service, tmp_path / "never-runs.wav", execution=2, queue=0.05)
        owner.join(5)
        assert not owner.is_alive()
    finally:
        service.close()


def test_whisper_hang_does_not_stop_worker_heartbeat_or_expire_lease(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "auth" / "users.db")
    outputs, inputs = tmp_path / "outputs", tmp_path / "data" / "input"
    project_id = services.create_project(name="whisper-heartbeat", outputs_root=outputs, input_root=inputs)["id"]
    job = store.submit("subtitle", [{"project_id": project_id, "stage": "subtitle", "options": {}}])
    service = _service()
    entered = threading.Event()

    def handler(*_args) -> None:
        entered.set()
        _call(service, tmp_path / "hang-transcribe-heartbeat.wav", execution=0.5)

    worker = Worker(store, outputs_root=outputs, input_root=inputs, handler=handler, ttl=0.2, heartbeat=0.03)
    thread = threading.Thread(target=worker.run)
    try:
        thread.start()
        assert entered.wait(5)
        first = store.get(job["id"])["items"][0]["heartbeat_at"]
        _wait_for(lambda: store.get(job["id"])["items"][0]["heartbeat_at"] > first, timeout=1)
        with store.connection() as connection:
            lease = connection.execute(
                "SELECT expires_at FROM project_leases WHERE project_id=?", (project_id,)
            ).fetchone()
        assert lease is not None and lease[0] > time.time()
        _wait_for(lambda: store.get(job["id"])["status"] == "retry_wait", timeout=3)
        item = store.get(job["id"])["items"][0]
        assert item["error_code"] == "RetryableWhisperTimeout"
        assert item["retry_count"] == 1
    finally:
        worker.stop_event.set()
        thread.join(5)
        service.close()
    assert not thread.is_alive()


def test_whisper_timeout_is_retryable(tmp_path: Path) -> None:
    assert job_execution.is_retryable(RetryableWhisperTimeout("hung"))
    assert job_execution.is_retryable(WhisperProcessCrashed("crashed"))
    assert not job_execution.is_retryable(ValueError("bad Whisper configuration"))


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


def test_retry_after_episode_11_only_processes_missing_ten_episodes(tmp_path: Path, monkeypatch) -> None:
    store = JobStore(tmp_path / "auth" / "users.db")
    outputs, inputs = tmp_path / "outputs", tmp_path / "data" / "input"
    project_id = services.create_project(name="whisper-resume", outputs_root=outputs, input_root=inputs)["id"]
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
                raise RetryableWhisperTimeout("isolated faster-whisper timed out")
            _write_episode(self.output, episode)
            return object()

    monkeypatch.setattr(tasks, "SubtitlePipeline", Pipeline)
    monkeypatch.setattr(tasks, "_write_generated_subtitle_summary", lambda *_a, **_k: None)
    job = store.submit("subtitle", [{"project_id": project_id, "stage": "subtitle", "options": {}}])
    worker = Worker(store, outputs_root=outputs, input_root=inputs)
    worker.acquire()
    try:
        worker.execute(worker.tick())
        assert store.get(job["id"])["status"] == "retry_wait"
        resumed = store.claim(worker.id, now=time.time() + 11)
        assert resumed is not None and resumed["attempt"] == 2
        worker.execute(resumed)
        assert store.get(job["id"])["status"] == "completed"
    finally:
        worker.close()

    assert attempted == [11, *range(11, 21)]
    assert all(path.stat().st_mtime_ns == stamp for path, stamp in before.items())
    assert job_execution.validate_subtitles(project_id, inputs, outputs)["subtitle_count"] == 20
    assert json.loads((outputs / project_id / "state.json").read_text())["status"] == "completed"


def test_worker_close_does_not_leave_whisper_orphan(tmp_path: Path, monkeypatch) -> None:
    service = _service()
    monkeypatch.setattr(whisper_process, "_SERVICE", service)
    store = JobStore(tmp_path / "auth" / "users.db")
    outputs, inputs = tmp_path / "outputs", tmp_path / "input"
    project_id = services.create_project(name="whisper-shutdown", outputs_root=outputs, input_root=inputs)["id"]
    store.submit("subtitle", [{"project_id": project_id, "stage": "subtitle", "options": {}}])
    worker = Worker(
        store,
        outputs_root=outputs,
        input_root=inputs,
        handler=lambda *_args: _call(service, tmp_path / "hang-transcribe-shutdown.wav", execution=30),
        heartbeat=0.03,
    )
    thread = threading.Thread(target=worker.run)
    thread.start()
    _wait_for(lambda: service.snapshot()["process_pid"] is not None)
    pid = int(service.snapshot()["process_pid"])
    worker.stop_event.set()
    thread.join(5)
    assert not thread.is_alive()
    assert not _alive(pid)
    assert whisper_process._SERVICE is None


def test_normal_public_asr_output_remains_subtitle_lines(tmp_path: Path, monkeypatch) -> None:
    service = _service()
    monkeypatch.setattr(whisper_process, "_SERVICE", service)
    try:
        lines = asr.transcribe_faster_whisper(
            tmp_path / "normal.wav",
            settings=SubtitleGenSettings(
                asr_model="large-v3-turbo",
                asr_device="cpu",
                asr_compute_type="int8",
            ),
        )
        assert len(lines) == 1
        assert isinstance(lines[0], SubtitleLine)
        assert lines[0].start_ms == 0 and lines[0].end_ms == 1000
    finally:
        whisper_process.shutdown_whisper_process_service()


def test_whisper_timeouts_are_independently_configurable(tmp_path: Path) -> None:
    defaults = SubtitleGenSettings()
    assert defaults.whisper_execution_timeout_sec == 600
    assert defaults.whisper_queue_timeout_sec == 1800
    path = tmp_path / "settings.yaml"
    path.write_text(
        "subtitle_gen:\n  whisper_execution_timeout_sec: 45\n  whisper_queue_timeout_sec: 900\n",
        encoding="utf-8",
    )
    configured = load_settings(path)
    assert configured.whisper_execution_timeout_sec == 45
    assert configured.whisper_queue_timeout_sec == 900


def test_crashed_whisper_process_is_rebuilt(tmp_path: Path) -> None:
    service = _service()
    try:
        with pytest.raises(WhisperProcessCrashed):
            _call(service, tmp_path / "crash.wav")
        generation = service.snapshot()["process_generation"]
        lines = _call(service, tmp_path / "after-crash.wav")
        assert lines[0]["text"].endswith(":after-crash")
        assert service.snapshot()["process_generation"] == generation + 1
    finally:
        service.close()
