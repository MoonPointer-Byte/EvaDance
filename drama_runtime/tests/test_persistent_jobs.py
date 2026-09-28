from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from slicer.atomic_io import atomic_write_json
from slicer.execution_guard import acquire_guard, execution_fds
from slicer.models import EpisodeSubtitle, SubtitleLine
from slicer.process_control import cleanup_orphan_media_processes, run_ffmpeg
from slicer.subtitle_gen.srt_utils import write_srt
from web.backend.app import create_app
from web.backend.auth import AuthStore
from web.backend import services, tasks
from web.backend.job_store import JobStore
from web.backend.job_execution import RetryableError, execute, validate_subtitles
from web.backend.worker import Worker


@pytest.fixture
def env(tmp_path):
    store = JobStore(tmp_path / "auth" / "users.db")
    outputs, inputs = tmp_path / "outputs", tmp_path / "data" / "input"
    return store, outputs, inputs


def project(env, name="p"):
    store, outputs, inputs = env
    return services.create_project(name=name, outputs_root=outputs, input_root=inputs)["id"]


def submit(env, pid, stage="subtitle", **options):
    return env[0].submit(stage, [{"project_id": pid, "stage": stage, "options": options}])


def worker(env, handler=None, **kwargs):
    w = Worker(env[0], outputs_root=env[1], input_root=env[2], handler=handler, **kwargs)
    w.acquire()
    return w


def test_migration_preserves_users_and_is_repeatable(tmp_path):
    path = tmp_path / "users.db"
    auth = AuthStore(path)
    auth.create_user(username="original", password="password1")
    before = auth.password_hash_for_test("original")
    JobStore(path)
    JobStore(path)
    assert auth.authenticate("original", "password1")
    assert auth.password_hash_for_test("original") == before
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT max(version) FROM task_schema_versions").fetchone()[0] == 4
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_queued_running_completed_and_restart_queue(env):
    pid = project(env)
    job = submit(env, pid)
    assert job["status"] == "queued"
    assert not (env[1] / pid / "task.lock").exists()
    recreated = JobStore(env[0].path)
    assert recreated.get(job["id"])["status"] == "queued"
    w = worker(env, lambda *_: {"ok": True})
    try:
        item = w.tick()
        assert recreated.get(job["id"])["status"] == "running"
        w.execute(item)
        assert recreated.get(job["id"])["status"] == "completed"
        assert not (env[1] / pid / "task.lock").exists()
    finally:
        w.close()


def test_two_slots_third_stays_queued_under_competing_connections(env):
    jobs = [submit(env, project(env, f"p{i}")) for i in range(10)]
    def claim(i):
        return JobStore(env[0].path).claim(f"worker-{i}")
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(claim, range(10)))
    assert sum(x is not None for x in results) == 2
    assert sum(env[0].get(j["id"])["status"] == "queued" for j in jobs) == 8


def test_same_project_only_one_lease(env):
    pid = project(env)
    first, second = submit(env, pid), submit(env, pid, "full")
    item = env[0].claim("a")
    assert item
    assert env[0].claim("b") is None
    assert env[0].get(second["id"])["status"] == "queued"
    env[0].finish(item, "completed")
    assert env[0].claim("b")["job_id"] == second["id"]


@pytest.mark.parametrize("error,retry", [(RuntimeError("bug"), False),
    (RetryableError("temporary"), True), (PermissionError("denied"), False),
    (FileNotFoundError("missing"), False), (TimeoutError("timeout"), True)])
def test_exception_retry_classification_and_lock_release(env, error, retry):
    pid = project(env)
    job = submit(env, pid)
    def fail(*_):
        raise error
    w = worker(env, fail)
    try:
        w.execute(w.tick())
        got = env[0].get(job["id"])
        assert got["status"] == ("retry_wait" if retry else "failed")
        assert json.loads((env[1] / pid / "state.json").read_text())["status"] == "failed"
        assert not (env[1] / pid / "task.lock").exists()
        with env[0].connection() as conn:
            assert conn.execute("SELECT count(*) FROM project_leases").fetchone()[0] == 0
        if retry:
            assert env[0].claim(w.id) is None
            item = env[0].claim(w.id, now=time.time() + 11)
            assert item["attempt"] == 2
            w.handler = lambda *_: {}
            w.execute(item)
            assert env[0].get(job["id"])["status"] == "completed"
    finally:
        w.close()


def test_retry_exhaustion_and_single_failed_item_retry(env):
    pids = [project(env, f"p{i}") for i in range(2)]
    job = env[0].submit("subtitle", [{"project_id": p, "stage": "subtitle", "options": {}} for p in pids])
    good = env[0].claim("w")
    env[0].finish(good, "completed")
    for attempt in range(4):
        bad = env[0].claim("w", now=time.time()+1000*(attempt+1))
        env[0].finish(bad, "failed", error=RetryableError("temp"), retryable=True)
    assert env[0].get(job["id"])["status"] == "failed"
    env[0].retry(job["id"], bad["id"])
    retried = env[0].claim("w")
    assert retried["id"] == bad["id"]
    assert env[0].get(job["id"])["items"][0]["status"] == "completed"


def test_expired_lease_recovers_and_old_token_cannot_finish(env):
    pid = project(env)
    job = submit(env, pid)
    old = env[0].claim("dead", ttl=-1)
    atomic_write_json(env[1] / pid / "task.lock", {"task_id": old["id"], "pid": 999999})
    w = worker(env, lambda *_: {})
    try:
        resumed = w.tick()
        assert resumed["id"] == old["id"]
        assert resumed["token"] != old["token"]
        assert not env[0].finish(old, "completed")
        env[0].heartbeat("dead")
        with env[0].connection() as conn:
            assert conn.execute("SELECT token FROM project_leases").fetchone()[0] == resumed["token"]
            assert conn.execute("SELECT count(*) FROM job_events WHERE status='interrupted'").fetchone()[0] == 1
        w.execute(resumed)
        assert env[0].get(job["id"])["status"] == "completed"
    finally:
        w.close()


def test_expired_lease_with_live_guard_is_not_stolen(env):
    pid = project(env)
    job = submit(env, pid)
    env[0].claim("live", ttl=-1)
    fd = acquire_guard(env[1] / pid / ".task.guard")
    w = worker(env)
    try:
        assert w.tick() is None
        assert env[0].get(job["id"])["status"] == "running"
    finally:
        os.close(fd)
        w.close()


def test_second_worker_rejected(env):
    w = worker(env)
    second = Worker(env[0], outputs_root=env[1], input_root=env[2])
    try:
        with pytest.raises(BlockingIOError):
            second.acquire()
    finally:
        w.close()


def test_cancel_queued_and_running_retains_lease(env):
    pid = project(env)
    job = submit(env, pid)
    env[0].cancel(job["id"])
    assert env[0].claim("w") is None
    job = submit(env, pid)
    item = env[0].claim("w")
    env[0].cancel(job["id"])
    with env[0].connection() as conn:
        assert conn.execute("SELECT count(*) FROM project_leases").fetchone()[0] == 1
    w = worker(env, lambda *_: pytest.fail("cancelled job executed"))
    try:
        w.execute(item)
        assert env[0].get(job["id"])["status"] == "cancelled"
    finally:
        w.close()


def write_episode(root, episode):
    lines = [SubtitleLine(index=1, start_ms=0, end_ms=1000, text=f"episode {episode}")]
    folder = root / f"ep{episode:02d}"
    write_srt(lines, folder / f"ep{episode:02d}.srt")
    atomic_write_json(folder / f"ep{episode:02d}.json", EpisodeSubtitle(episode=episode, lines=lines, subtitle_missing=False, subtitle_source="original").model_dump())


def test_resume_20_of_35_and_final_validation(env, monkeypatch):
    pid = project(env)
    for ep in range(1, 36):
        (env[2] / pid / f"{ep}.mp4").write_bytes(b"video")
        if ep <= 20:
            write_episode(env[1] / pid / "episode_subtitles", ep)
    before = {p: p.stat().st_mtime_ns for p in (env[1] / pid / "episode_subtitles").rglob("*") if p.is_file()}
    generated = []
    class Pipeline:
        def __init__(self, **kwargs):
            self.output = kwargs["output_root"]
        def process_video(self, *, episode, **kwargs):
            generated.append(episode)
            write_episode(self.output, episode)
            return object()
    monkeypatch.setattr(tasks, "SubtitlePipeline", Pipeline)
    monkeypatch.setattr(tasks, "_write_generated_subtitle_summary", lambda *a, **k: None)
    job = submit(env, pid, force=True)
    env[0].claim("dead", ttl=-1)
    w = worker(env)
    try:
        w.execute(w.tick())
        assert generated == list(range(21, 36))
        assert all(p.stat().st_mtime_ns == stamp for p, stamp in before.items())
        assert env[0].get(job["id"])["status"] == "completed"
        assert validate_subtitles(pid, env[2], env[1])["subtitle_count"] == 35
    finally:
        w.close()


def test_batch_creation_crash_keeps_project_id_and_complete_json(env):
    source = env[1].parent / "source"
    source.mkdir()
    for ep in range(1, 3):
        (source / f"{ep}.mp4").write_bytes(b"video")
        (source / f"{ep}.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhello\n")
    pid = "reserved-project"
    job = env[0].submit("batch_import", [{"project_id": pid, "stage": "batch_import",
        "drama_id": "42", "drama_name": "test", "project_name": "test", "asset_code": "X",
        "source_dir": str(source), "resource_dir": str(source), "episode_count": 2}])
    (env[1] / pid).mkdir(parents=True)  # Crash between mkdir and metadata write.
    w = worker(env)
    try:
        w.execute(w.tick())
        got = env[0].get(job["id"])
        assert got["status"] == "completed", got
        assert sorted(p.name for p in env[1].iterdir() if not p.name.startswith(".")) == [pid]
        assert validate_subtitles(pid, env[2], env[1])["subtitle_count"] == 2
    finally:
        w.close()


def test_uploaded_subtitle_resume_does_not_rewrite(env):
    pid = project(env)
    (env[2] / pid / "1.mp4").write_bytes(b"video")
    (env[2] / pid / "1.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhello\n")
    tasks.run_subtitle_job(project_id=pid, outputs_root=env[1], input_root=env[2])
    output = env[1] / pid / "episode_subtitles" / "ep01"
    before = {p: p.stat().st_mtime_ns for p in output.iterdir()}
    tasks.run_subtitle_job(project_id=pid, outputs_root=env[1], input_root=env[2])
    assert all(p.stat().st_mtime_ns == stamp for p, stamp in before.items())


def test_api_restarts_keep_queue_and_prevent_deleting_queued_project(env):
    app = create_app(outputs_root=env[1], input_root=env[2], auth_db_path=env[0].path)
    client = TestClient(app)
    client.post("/api/auth/login", json={"username": "LW", "password": "123456"})
    pid = project(env)
    response = client.post(f"/api/projects/{pid}/process", json={"stage": "subtitle"})
    assert response.json()["status"] == "queued"
    assert client.get(f"/api/projects/{pid}/status").json()["status"] == "queued"
    assert client.delete(f"/api/projects/{pid}").status_code == 409
    app2 = create_app(outputs_root=env[1], input_root=env[2], auth_db_path=env[0].path)
    assert app2.state.job_store.get(response.json()["job_id"])["status"] == "queued"


def test_heartbeat_independent_of_long_handler(env):
    pid = project(env)
    job = submit(env, pid)
    entered, release = threading.Event(), threading.Event()
    def handler(*_):
        entered.set()
        assert release.wait(5)
    w = Worker(env[0], outputs_root=env[1], input_root=env[2], handler=handler, ttl=1, heartbeat=.05)
    thread = threading.Thread(target=w.run)
    thread.start()
    try:
        assert entered.wait(5)
        first = env[0].get(job["id"])["items"][0]["heartbeat_at"]
        deadline = time.monotonic() + 3
        while env[0].get(job["id"])["items"][0]["heartbeat_at"] <= first:
            assert time.monotonic() < deadline
            time.sleep(.02)
    finally:
        w.stop_event.set()
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert env[0].get(job["id"])["status"] == "completed"


def test_real_sigkill_worker_recovery(env):
    pid = project(env)
    job = submit(env, pid)
    ready = env[1].parent / "ready"
    code = """
import sys,time
from pathlib import Path
from web.backend.job_store import JobStore
from web.backend.worker import Worker
def handler(*args):
    Path(sys.argv[4]).touch()
    time.sleep(30)
Worker(JobStore(Path(sys.argv[1])),outputs_root=Path(sys.argv[2]),input_root=Path(sys.argv[3]),handler=handler,ttl=.2,heartbeat=.05).run()
"""
    process = subprocess.Popen([sys.executable, "-c", code, str(env[0].path), str(env[1]), str(env[2]), str(ready)])
    try:
        deadline = time.monotonic()+10
        while not ready.exists():
            assert process.poll() is None
            assert time.monotonic() < deadline
            time.sleep(.03)
        process.kill()
        process.wait(5)
        time.sleep(.25)
        w = worker(env, lambda *_: {})
        try:
            resumed = w.tick()
            assert resumed["attempt"] == 2
            w.execute(resumed)
            assert env[0].get(job["id"])["status"] == "completed"
            assert not (env[1] / pid / "task.lock").exists()
        finally:
            w.close()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(5)


def test_orphan_media_process_holds_inherited_guard(tmp_path):
    guard, ready, done = tmp_path / "guard", tmp_path / "ready", tmp_path / "done"
    code = """
import os,sys,time,subprocess
from pathlib import Path
from slicer.execution_guard import acquire_guard,execution_fds
from slicer.process_control import run_ffmpeg
fd=acquire_guard(Path(sys.argv[1])); execution_fds.set((fd,))
run_ffmpeg([sys.executable,'-c','import time,sys;from pathlib import Path;Path(sys.argv[1]).touch();time.sleep(1);Path(sys.argv[2]).touch()',sys.argv[2],sys.argv[3]])
"""
    process = subprocess.Popen([sys.executable, "-c", code, str(guard), str(ready), str(done)])
    try:
        deadline = time.monotonic()+5
        while not ready.exists():
            assert time.monotonic() < deadline
            time.sleep(.02)
        process.kill()
        process.wait(5)
        with pytest.raises(BlockingIOError):
            acquire_guard(guard)
        while not done.exists():
            assert time.monotonic() < deadline
            time.sleep(.02)
        # Child has written done immediately before exiting; wait for actual FD closure.
        while True:
            try:
                fd = acquire_guard(guard)
                os.close(fd)
                break
            except BlockingIOError:
                assert time.monotonic() < deadline
                time.sleep(.01)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(5)


@pytest.mark.skipif(os.name != "posix", reason="process-group cleanup requires POSIX")
def test_worker_crash_media_cleanup_releases_guards_and_allows_resume(env):
    pid = project(env)
    job = submit(env, pid)
    ready = env[1].parent / "media-ready"
    media_pid_path = env[1].parent / "media.pid"
    registry = env[1].parent / "media-registry"
    code = """
import os,sys,time
from pathlib import Path
from web.backend.job_store import JobStore
from web.backend.worker import Worker
from slicer.process_control import run_ffmpeg
def handler(*args):
    run_ffmpeg([sys.executable,'-c','import os,time,sys;from pathlib import Path;Path(sys.argv[1]).write_text(str(os.getpid()));Path(sys.argv[2]).touch();time.sleep(30)',sys.argv[4],sys.argv[5]], timeout_sec=60, operation='crash-test')
Worker(JobStore(Path(sys.argv[1])),outputs_root=Path(sys.argv[2]),input_root=Path(sys.argv[3]),handler=handler,ttl=.2,heartbeat=.05).run()
"""
    process_env = {
        **os.environ,
        "DRAMA_MEDIA_PROCESS_REGISTRY_DIR": str(registry),
        "PYTHONPATH": os.pathsep.join((str(Path(__file__).resolve().parents[1]), os.environ.get("PYTHONPATH", ""))),
    }
    process = subprocess.Popen(
        [sys.executable, "-c", code, str(env[0].path), str(env[1]), str(env[2]), str(media_pid_path), str(ready)],
        env=process_env,
    )
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() or not list(registry.glob("*.json")):
            assert process.poll() is None
            assert time.monotonic() < deadline
            time.sleep(.03)
        media_pid = int(media_pid_path.read_text())
        process.kill()
        process.wait(5)

        with pytest.raises(BlockingIOError):
            acquire_guard(env[1] / pid / ".task.guard")
        assert cleanup_orphan_media_processes(registry, owner_pid=process.pid, termination_grace_sec=.1) == [media_pid]

        deadline = time.monotonic() + 5
        while True:
            try:
                os.kill(media_pid, 0)
            except ProcessLookupError:
                break
            assert time.monotonic() < deadline
            time.sleep(.03)

        time.sleep(.25)
        resumed_worker = worker(env, lambda *_: {})
        try:
            resumed = resumed_worker.tick()
            assert resumed["attempt"] == 2
            resumed_worker.execute(resumed)
            assert env[0].get(job["id"])["status"] == "completed"
        finally:
            resumed_worker.close()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(5)
        cleanup_orphan_media_processes(registry, owner_pid=process.pid, termination_grace_sec=.1)


@pytest.mark.skipif(os.name != "posix", reason="process-group cancellation requires POSIX")
def test_running_media_observes_job_cancel_and_leaves_no_final_output(env):
    pid = project(env)
    job = submit(env, pid)
    ready = env[1].parent / "cancel-media-ready"
    media_pid_path = env[1].parent / "cancel-media.pid"
    partial = env[1] / pid / "render.part.mp4"
    final = env[1] / pid / "render.mp4"

    def handler(*_args):
        run_ffmpeg(
            [
                sys.executable,
                "-c",
                "import os,time,sys;from pathlib import Path;Path(sys.argv[1]).write_text(str(os.getpid()));Path(sys.argv[2]).write_bytes(b'partial');Path(sys.argv[3]).touch();time.sleep(30)",
                str(media_pid_path),
                str(partial),
                str(ready),
            ],
            timeout_sec=60,
            termination_grace_sec=.2,
            operation="cancel-integration-test",
            output_path=partial,
        )
        partial.replace(final)

    active_worker = Worker(env[0], outputs_root=env[1], input_root=env[2], handler=handler, heartbeat=.03)
    thread = threading.Thread(target=active_worker.run)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not ready.exists():
            assert thread.is_alive()
            assert time.monotonic() < deadline
            time.sleep(.02)
        media_pid = int(media_pid_path.read_text())
        env[0].cancel(job["id"])
        while env[0].get(job["id"])["status"] != "cancelled":
            assert time.monotonic() < deadline
            time.sleep(.02)
        with pytest.raises(ProcessLookupError):
            os.kill(media_pid, 0)
        assert not partial.exists()
        assert not final.exists()
    finally:
        active_worker.stop_event.set()
        thread.join(5)
        if media_pid_path.exists():
            try:
                os.kill(int(media_pid_path.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.parametrize("broken", ["", '{"task_id":', "null", "[]"])
def test_corrupt_lock_projection_is_recoverable(env, broken):
    pid = project(env)
    job = submit(env, pid)
    env[0].claim("dead", ttl=-1)
    (env[1] / pid / "task.lock").write_text(broken)
    w = worker(env, lambda *_: {})
    try:
        w.execute(w.tick())
        assert env[0].get(job["id"])["status"] == "completed"
    finally:
        w.close()


def test_cancel_with_retryable_error_is_terminal(env):
    pid = project(env)
    job = submit(env, pid)
    item = env[0].claim("w")
    env[0].cancel(job["id"])
    env[0].finish(item, "failed", error=RetryableError("temporary"), retryable=True)
    assert env[0].get(job["id"])["status"] == "cancelled"
    assert env[0].claim("w", now=time.time()+1000) is None


def test_cancel_item_does_not_cancel_batch_siblings(env):
    pids = [project(env, f"p{i}") for i in range(2)]
    job = env[0].submit("subtitle", [{"project_id": p, "stage": "subtitle", "options": {}} for p in pids])
    env[0].cancel_item(job["id"], job["items"][0]["id"])
    item = env[0].claim("w")
    assert item["project_id"] == pids[1]
    assert not env[0].is_cancelled(item)


def test_duplicate_batch_submission_is_atomic(env):
    item = {"project_id": "p", "stage": "batch_import", "drama_id": "42"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        def create(_):
            try:
                return env[0].submit("batch_import", [item])
            except ValueError:
                return None
        jobs = list(pool.map(create, range(2)))
    assert sum(j is not None for j in jobs) == 1
    assert len(env[0].list()) == 1


def test_running_query_not_limited_by_100_new_jobs(env):
    pid = project(env)
    job = submit(env, pid)
    env[0].claim("w")
    for _ in range(101):
        submit(env, pid)
    env[0].cancel(job["id"])
    running = env[0].running("w")
    assert len(running) == 1
    assert running[0]["job_cancel_requested"]


def test_cancel_crash_retry_clears_old_control(env):
    pid = project(env)
    job = submit(env, pid)
    old = env[0].claim("dead", ttl=-1)
    atomic_write_json(env[1] / pid / "task_control.json", {"task_id": old["id"], "action": "pause"})
    env[0].cancel(job["id"])
    def handler(item, *_):
        tasks._raise_if_paused(env[1] / pid / "task_control.json", item["id"])
    w = worker(env, handler)
    try:
        w.recover()
        assert env[0].get(job["id"])["status"] == "cancelled"
        env[0].retry(job["id"])
        w.execute(w.tick())
        assert env[0].get(job["id"])["status"] == "completed"
    finally:
        w.close()


def test_migration_rollback_preserves_old_database(tmp_path, monkeypatch):
    path = tmp_path / "users.db"
    auth = AuthStore(path)
    original = JobStore._migration_two
    def fail(_):
        raise RuntimeError("injected migration failure")
    monkeypatch.setattr(JobStore, "_migration_two", staticmethod(fail))
    with pytest.raises(RuntimeError):
        JobStore(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 1
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone()
    monkeypatch.setattr(JobStore, "_migration_two", staticmethod(original))
    JobStore(path)
    assert auth.authenticate("LW", "123456")


def test_legacy_import_crash_is_idempotent(env):
    from web.backend.legacy_jobs import import_legacy
    pid = project(env)
    path = env[1] / pid / "task.lock"
    old = {"task_id": "old", "pid": 999999, "stage": "subtitle"}
    atomic_write_json(path, old)
    import_legacy(env[0], env[1], env[2])
    atomic_write_json(path, old)  # Simulate crash before old lock archive.
    import_legacy(env[0], env[1], env[2])
    assert len(env[0].list()) == 1


def test_final_validation_rejects_parseable_but_truncated_srt(env):
    pid = project(env)
    (env[2] / pid / "1.mp4").write_bytes(b"video")
    write_episode(env[1] / pid / "episode_subtitles", 1)
    srt = env[1] / pid / "episode_subtitles" / "ep01" / "ep01.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nwrong partial result\n")
    with pytest.raises(tasks.ProcessRequestError):
        validate_subtitles(pid, env[2], env[1])


def test_uvicorn_process_restart_then_independent_worker_executes(env):
    import socket
    import urllib.request
    import urllib.error
    import http.cookiejar
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    contract_path = env[1].parent / "eva-drama-runtime-contract.json"
    process_env = {**os.environ, "WORKBENCH_AUTH_DB_PATH": str(env[0].path),
        "WORKBENCH_OUTPUTS_ROOT": str(env[1]), "WORKBENCH_INPUT_ROOT": str(env[2]),
        "DRAMA_RUNTIME_CONTRACT_PATH": str(contract_path)}
    # The integrated Worker requires the same path contract that the EVA API
    # plugin writes during startup. This standalone process test supplies that
    # boundary explicitly while preserving its restart/recovery assertions.
    from drama_runtime_config import resolve_drama_runtime_paths, write_api_runtime_contract
    runtime_paths = resolve_drama_runtime_paths(project_root=Path(__file__).resolve().parents[2], environ=process_env)
    write_api_runtime_contract(runtime_paths, contract_path=contract_path)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def request(path, data=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}"+path,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json"})
        with opener.open(req, timeout=2) as response:
            return json.load(response)
    def start_api():
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "web.backend.app:create_app", "--factory",
            "--host", "127.0.0.1", "--port", str(port)], env=process_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic()+10
        while True:
            try:
                request("/api/health")
                return proc
            except (urllib.error.URLError, TimeoutError):
                assert proc.poll() is None
                assert time.monotonic() < deadline
                time.sleep(.03)
    api = start_api()
    executor = None
    try:
        request("/api/auth/login", {"username": "LW", "password": "123456"})
        pid = request("/api/projects", {"name": "restart-integration"})["project"]["id"]
        (env[2] / pid / "1.mp4").write_bytes(b"video")
        (env[2] / pid / "1.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhello\n")
        accepted = request(f"/api/projects/{pid}/process", {"stage": "subtitle"})
        assert accepted["status"] == "queued"
        api.terminate()
        api.wait(5)
        api = start_api()
        request("/api/auth/login", {"username": "LW", "password": "123456"})
        assert request(f"/api/jobs/{accepted['job_id']}")["job"]["status"] == "queued"
        executor = subprocess.Popen([sys.executable, "-m", "web.backend.worker", "--db", str(env[0].path),
            "--outputs", str(env[1]), "--input", str(env[2])], env=process_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic()+15
        while True:
            job = request(f"/api/jobs/{accepted['job_id']}")["job"]
            if job["status"] in {"failed", "completed"}:
                assert job["status"] == "completed", job
                break
            assert executor.poll() is None
            assert time.monotonic() < deadline
            time.sleep(.05)
        assert validate_subtitles(pid, env[2], env[1])["subtitle_count"] == 1
    finally:
        for proc in (api, executor):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                proc.wait(10)
