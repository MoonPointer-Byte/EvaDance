from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from backend.plugins.tools_video_edit import service as edit
from backend.plugins.tools_video_review import service as review
from drama_runtime.slicer.process_control import (
    MediaExecutionCancelled,
    MediaExecutionTimeout,
)


def _wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition was not reached")


def _assert_dead(pid: int) -> None:
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.02)
    raise AssertionError(f"runner pid {pid} remained alive")


@pytest.fixture(autouse=True)
def _clear_runner_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    edit.shutdown_runners(reason="test_setup")
    review.shutdown_runners(reason="test_setup")
    edit._jobs.clear()
    review._jobs.clear()
    monkeypatch.setattr(edit, "runner_registry_dir", lambda: tmp_path / "edit-registry")
    monkeypatch.setattr(review, "runner_registry_dir", lambda: tmp_path / "review-registry")
    monkeypatch.setattr(edit, "_append_job_log", lambda *_args, **_kwargs: None)
    yield
    edit.shutdown_runners(reason="test_teardown")
    review.shutdown_runners(reason="test_teardown")
    edit._jobs.clear()
    review._jobs.clear()


def _install_job(module, job_id: str, project_id: str) -> threading.Event:
    cancel = threading.Event()
    module._jobs[job_id] = {
        "proc": None,
        "thread": None,
        "logs": [],
        "cancel_event": cancel,
        "project_id": project_id,
        "deadline_monotonic": time.monotonic() + 30,
    }
    return cancel


def test_video_edit_runner_completes_normally(tmp_path: Path) -> None:
    job_id, project_id = "edit-ok", "project-edit"
    _install_job(edit, job_id, project_id)
    output = tmp_path / "edit.mp4"
    result = edit._run_cmd(
        [sys.executable, "-c", "from pathlib import Path;import sys;print('edit-ok');Path(sys.argv[1]).write_text('ok')", str(output)],
        job_id=job_id,
        project_id=project_id,
        output_path=output,
    )
    assert result.returncode == 0
    assert output.read_text() == "ok"
    assert list((tmp_path / "edit-registry").glob("*.json")) == []


def test_video_review_runner_completes_normally(tmp_path: Path) -> None:
    job_id, project_id = "review-ok", "project-review"
    _install_job(review, job_id, project_id)
    artifact = tmp_path / "artifact"
    artifact.mkdir()
    output = artifact / "report.xlsx"
    lines: list[str] = []
    result = review._run_runner_process(
        [sys.executable, "-c", "from pathlib import Path;import sys;print('review-ok');Path(sys.argv[1]).write_text('ok')", str(output)],
        job_id=job_id,
        project_id=project_id,
        artifact=artifact,
        env=os.environ.copy(),
        output_path=output,
        line_callback=lines.append,
    )
    assert result.returncode == 0
    assert output.read_text() == "ok"
    assert lines == ["review-ok"]
    assert list((tmp_path / "review-registry").glob("*.json")) == []


@pytest.mark.parametrize("runner", ["edit", "review"])
@pytest.mark.skipif(os.name != "posix", reason="PGID assertions require POSIX")
def test_runner_timeout_kills_pgid_and_removes_partial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: str) -> None:
    module = edit if runner == "edit" else review
    job_id, project_id = f"{runner}-timeout", f"project-{runner}"
    _install_job(module, job_id, project_id)
    monkeypatch.setattr(module, f"video_{runner}_execution_timeout_sec", lambda: 0.15)
    monkeypatch.setattr(module, "runner_termination_grace_sec", lambda: 0.1)
    pid_path, output = tmp_path / f"{runner}.pid", tmp_path / f"{runner}.part"
    command = [
        sys.executable,
        "-c",
        "import os,signal,sys,time;from pathlib import Path;Path(sys.argv[1]).write_text(str(os.getpid()));Path(sys.argv[2]).write_text('partial');signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(30)",
        str(pid_path),
        str(output),
    ]
    with pytest.raises(MediaExecutionTimeout):
        if runner == "edit":
            edit._run_cmd(command, job_id=job_id, project_id=project_id, output_path=output)
        else:
            artifact = tmp_path / "review-artifact"
            artifact.mkdir()
            review._run_runner_process(
                command,
                job_id=job_id,
                project_id=project_id,
                artifact=artifact,
                env=os.environ.copy(),
                output_path=output,
                line_callback=lambda _line: None,
            )
    _assert_dead(int(pid_path.read_text()))
    assert not output.exists()


@pytest.mark.parametrize("runner", ["edit", "review"])
@pytest.mark.skipif(os.name != "posix", reason="PGID assertions require POSIX")
def test_runner_cancel_stops_tree_and_removes_partial(tmp_path: Path, runner: str) -> None:
    module = edit if runner == "edit" else review
    job_id, project_id = f"{runner}-cancel", f"project-{runner}"
    cancel = _install_job(module, job_id, project_id)
    pid_path, output = tmp_path / f"{runner}.pid", tmp_path / f"{runner}.part"
    caught: list[BaseException] = []
    command = [
        sys.executable,
        "-c",
        "import os,sys,time;from pathlib import Path;Path(sys.argv[1]).write_text(str(os.getpid()));Path(sys.argv[2]).write_text('partial');time.sleep(30)",
        str(pid_path),
        str(output),
    ]

    def execute_runner() -> None:
        try:
            if runner == "edit":
                edit._run_cmd(command, job_id=job_id, project_id=project_id, output_path=output)
            else:
                artifact = tmp_path / "review-artifact"
                artifact.mkdir()
                review._run_runner_process(
                    command,
                    job_id=job_id,
                    project_id=project_id,
                    artifact=artifact,
                    env=os.environ.copy(),
                    output_path=output,
                    line_callback=lambda _line: None,
                )
        except BaseException as exc:  # test transport
            caught.append(exc)

    thread = threading.Thread(target=execute_runner)
    thread.start()
    _wait_for(pid_path.exists)
    cancel.set()
    thread.join(5)
    assert not thread.is_alive()
    assert len(caught) == 1 and isinstance(caught[0], MediaExecutionCancelled)
    _assert_dead(int(pid_path.read_text()))
    assert not output.exists()


@pytest.mark.parametrize("module", [edit, review])
def test_shutdown_cancels_and_joins_active_runner(tmp_path: Path, module) -> None:
    runner = "edit" if module is edit else "review"
    job_id, project_id = f"{runner}-shutdown", f"project-{runner}"
    _install_job(module, job_id, project_id)
    pid_path = tmp_path / f"{runner}.pid"
    errors: list[BaseException] = []

    def target() -> None:
        try:
            command = [sys.executable, "-c", "import os,sys,time;from pathlib import Path;Path(sys.argv[1]).write_text(str(os.getpid()));time.sleep(30)", str(pid_path)]
            if module is edit:
                edit._run_cmd(command, job_id=job_id, project_id=project_id)
            else:
                artifact = tmp_path / "shutdown-artifact"
                artifact.mkdir()
                review._run_runner_process(command, job_id=job_id, project_id=project_id, artifact=artifact, env=os.environ.copy(), output_path=None, line_callback=lambda _line: None)
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=target)
    module._jobs[job_id]["thread"] = thread
    thread.start()
    _wait_for(pid_path.exists)
    module.shutdown_runners(reason="backend_shutdown")
    assert not thread.is_alive()
    assert errors and isinstance(errors[0], MediaExecutionCancelled)
    _assert_dead(int(pid_path.read_text()))


@pytest.mark.parametrize("runner", ["edit", "review"])
def test_runner_lifecycle_log_contains_job_project_pid(caplog: pytest.LogCaptureFixture, tmp_path: Path, runner: str) -> None:
    module = edit if runner == "edit" else review
    job_id, project_id = f"{runner}-log", f"project-{runner}"
    _install_job(module, job_id, project_id)
    with caplog.at_level(logging.INFO):
        if runner == "edit":
            edit._run_cmd([sys.executable, "-c", "pass"], job_id=job_id, project_id=project_id)
        else:
            artifact = tmp_path / "log-artifact"
            artifact.mkdir()
            review._run_runner_process([sys.executable, "-c", "pass"], job_id=job_id, project_id=project_id, artifact=artifact, env=os.environ.copy(), output_path=None, line_callback=lambda _line: None)
    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert f"runner_type=video_{runner}" in messages
    assert f"job_id={job_id}" in messages
    assert f"project_id={project_id}" in messages
    assert "pid=" in messages and "pgid=" in messages
    assert "timeout=false" in messages and "cancel=false" in messages


@pytest.mark.skipif(os.name != "posix", reason="orphan recovery requires POSIX")
def test_runner_crash_recovery_kills_orphan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = tmp_path / "edit-registry"
    monkeypatch.setattr(edit, "runner_registry_dir", lambda: registry)
    ready, media_pid_path = tmp_path / "ready", tmp_path / "media.pid"
    code = """
import os,sys,time
from pathlib import Path
from backend.plugins.tools_video_edit import service
service.runner_registry_dir=lambda: Path(sys.argv[1])
service._append_job_log=lambda *a,**k: None
service._jobs['crash']={'proc':None,'thread':None,'logs':[],'cancel_event':__import__('threading').Event(),'project_id':'p','deadline_monotonic':time.monotonic()+60}
service._run_cmd([sys.executable,'-c','import os,sys,time;from pathlib import Path;Path(sys.argv[1]).write_text(str(os.getpid()));Path(sys.argv[2]).touch();time.sleep(30)',sys.argv[2],sys.argv[3]],job_id='crash',project_id='p')
"""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1] / "drama_runtime")))}
    owner = subprocess.Popen([sys.executable, "-c", code, str(registry), str(media_pid_path), str(ready)], env=env)
    try:
        _wait_for(lambda: ready.exists() and bool(list(registry.glob("*.json"))))
        media_pid = int(media_pid_path.read_text())
        owner.kill()
        owner.wait(5)
        assert edit.recover_orphan_runners() == [media_pid]
        _assert_dead(media_pid)
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(5)


def test_repeated_video_edit_start_does_not_create_second_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[tuple] = []

    class FakeThread:
        def __init__(self, *, target, args, daemon):
            self.target, self.args, self.daemon = target, args, daemon

        def start(self) -> None:
            started.append(self.args)

        def join(self, timeout=None) -> None:
            return None

    monkeypatch.setattr(edit, "_ensure_tables", lambda: None)
    monkeypatch.setattr(edit, "get_project", lambda _project_id: {"project_id": "project-one"})
    monkeypatch.setattr(edit, "resolve_ffmpeg_dir", lambda _value: "/ffmpeg")
    monkeypatch.setattr(edit, "execute", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(edit, "max_concurrent_jobs", lambda: 1)
    monkeypatch.setattr(edit.threading, "Thread", FakeThread)

    first = edit.start_render("project-one")
    with pytest.raises(RuntimeError, match="并发已满"):
        edit.start_render("project-one")

    assert first["status"] == "running"
    assert len(started) == 1
    assert len(edit._jobs) == 1


def test_repeated_video_review_start_does_not_create_second_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[tuple] = []
    engine = tmp_path / "engine.py"
    engine.write_text("pass", encoding="utf-8")

    class FakeThread:
        def __init__(self, *, target, args, daemon):
            self.target, self.args, self.daemon = target, args, daemon

        def start(self) -> None:
            started.append(self.args)

        def join(self, timeout=None) -> None:
            return None

    settings = {
        "api_key": "key", "ffmpeg_dir": "/ffmpeg", "default_mode": "balanced",
        "default_lang": "", "default_blooper": 1, "default_cncheck": 1,
        "default_stylecheck": 1, "default_contcheck": 1, "default_violcheck": 1,
        "default_viol_region": "general",
    }
    monkeypatch.setattr(review, "_engine_script", lambda: engine)
    monkeypatch.setattr(review, "ensure_vr_settings", lambda: settings)
    monkeypatch.setattr(review, "resolve_cred", lambda *_args: "key")
    monkeypatch.setattr(review, "resolve_ffmpeg_dir", lambda _value: "/ffmpeg")
    monkeypatch.setattr(review, "materialize_inputs", lambda *_args, **_kwargs: ([str(tmp_path / "video.mp4")], []))
    monkeypatch.setattr(review, "module_data_dir", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr(review, "execute", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(review, "max_concurrent_jobs", lambda: 1)
    monkeypatch.setattr(review.threading, "Thread", FakeThread)

    first = review.start_job({"inputs": ["video.mp4"]})
    with pytest.raises(RuntimeError, match="上限 1"):
        review.start_job({"inputs": ["video.mp4"]})

    assert first["status"] == "running"
    assert len(started) == 1
    assert len(review._jobs) == 1


def test_video_edit_cancel_preserves_cancelled_job_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    job_id = "edit-status-cancelled"
    _install_job(edit, job_id, "project-edit")
    statements: list[str] = []
    monkeypatch.setattr(
        edit, "_render_project",
        lambda *_args: (_ for _ in ()).throw(MediaExecutionCancelled("cancelled")),
    )
    monkeypatch.setattr(edit, "execute", lambda sql, *_args, **_kwargs: statements.append(sql))
    monkeypatch.setattr(edit, "work_root", lambda: tmp_path)

    edit._run_job_thread(job_id, "project-edit")

    assert any("status='cancelled'" in sql for sql in statements)
    assert job_id not in edit._jobs


def test_video_review_cancel_preserves_cancelled_job_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    job_id = "review-status-cancelled"
    _install_job(review, job_id, "project-review")
    artifact = tmp_path / "review-status"
    artifact.mkdir()
    statements: list[str] = []
    cleaned: list[str] = []
    monkeypatch.setattr(review, "ensure_vr_settings", lambda: {"ffmpeg_dir": ""})
    monkeypatch.setattr(review, "_prepare_env", lambda _row: os.environ.copy())
    monkeypatch.setattr(review, "_build_cmd", lambda *_args, **_kwargs: [sys.executable, "-c", "pass"])
    monkeypatch.setattr(review, "resolve_ffmpeg_dir", lambda _value: "")
    # Preserve the real production rule-version contract while exercising cancellation.
    monkeypatch.setattr(review, "review_policy", lambda payload, row=None: {"review_version": payload.get("review_version")})
    monkeypatch.setattr(
        review, "_run_runner_process",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(MediaExecutionCancelled("cancelled")),
    )
    monkeypatch.setattr(review, "execute", lambda sql, *_args, **_kwargs: statements.append(sql))
    monkeypatch.setattr(review, "_cleanup_job_inputs", lambda _payload: cleaned.append("inputs"))
    monkeypatch.setattr(review, "_cleanup_job_artifact", lambda _artifact: cleaned.append("artifact"))

    review._run_job_thread(
        job_id,
        {"inputs": [], "project_id": "project-review", "mode": "balanced"},
        artifact,
    )

    assert any("status='cancelled'" in sql for sql in statements)
    assert cleaned == ["inputs", "artifact"]
    assert job_id not in review._jobs
