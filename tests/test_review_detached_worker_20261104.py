"""Regression tests for the opt-in detached backend video-review worker."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from backend.plugins.tools_video_review import background_job, service


def test_sidecar_opt_in_is_explicit(monkeypatch):
    monkeypatch.delenv("VIDEO_REVIEW_DETACHED_RUNNER", raising=False)
    assert service._detached_worker_enabled() is False
    monkeypatch.setenv("VIDEO_REVIEW_DETACHED_RUNNER", "1")
    assert service._detached_worker_enabled() is True


def test_sidecar_pid_reuse_must_match_random_job_id(tmp_path, monkeypatch):
    jid = "0123456789abcdef"
    (tmp_path / "sidecar.pid").write_text("20261")
    monkeypatch.setattr(service.subprocess, "run", lambda *a, **kw:
        SimpleNamespace(returncode=0, stdout="python -m backend.plugins.tools_video_review.background_job otherjobid"))
    assert not service._sidecar_alive(jid, tmp_path)
    monkeypatch.setattr(service.subprocess, "run", lambda *a, **kw:
        SimpleNamespace(returncode=0, stdout=f"python -m backend.plugins.tools_video_review.background_job {jid}"))
    assert service._sidecar_alive(jid, tmp_path)


def test_worker_writes_private_payload_and_starts_detached(tmp_path, monkeypatch):
    got = {}

    def fake_popen(*args, **kwargs):
        got["cmd"] = args[0]
        got["args"] = kwargs
        return SimpleNamespace(pid=99991, poll=lambda: None)

    monkeypatch.setattr(service.subprocess, "Popen", fake_popen)
    worker = service._spawn_review_sidecar(
        "0123456789abcdef", {"inputs": ["mock-url"], "url_headers": {"Cookie": "private"}},
        tmp_path,
    )
    assert worker.pid == 99991
    assert got["args"]["start_new_session"] is True
    assert got["args"]["stdin"] == service.subprocess.DEVNULL
    assert got["cmd"][-1] == "0123456789abcdef"
    saved = tmp_path / "payload.private.json"
    assert saved.stat().st_mode & 0o077 == 0
    assert json.loads(saved.read_text())["url_headers"] == {"Cookie": "private"}


def test_reap_keeps_remote_machine_and_reconnects_local_sidecar(tmp_path, monkeypatch):
    root = tmp_path / "jobs"
    root.mkdir()
    local = root / "0123456789abcdef"
    local.mkdir()
    remote = tmp_path / "other-host" / "1234567890abcdef"
    monkeypatch.setattr(service, "jobs_root", lambda: root)
    monkeypatch.setattr(service, "recover_orphan_runners", lambda: [])
    monkeypatch.setattr(service, "_ensure_tables", lambda: None)
    monkeypatch.setattr(service, "list_running_job_ids", lambda: [])
    monkeypatch.setattr(service, "_sidecar_alive", lambda j, p: p == local)
    monkeypatch.setattr(service, "fetchall", lambda *_: [
        {"job_id": "0123456789abcdef", "artifact_dir": str(local), "created_at": None},
        {"job_id": "1234567890abcdef", "artifact_dir": str(remote), "created_at": None},
    ])
    monkeypatch.setattr(service, "execute", lambda *_: (_ for _ in ()).throw(AssertionError("Remote job was failed")))
    try:
        service._jobs.clear()
        assert service.reap_stale_running_jobs() == 0
        assert service._jobs["0123456789abcdef"]["proc"].poll() is None
    finally:
        service._jobs.clear()


def test_cancel_after_http_restart_uses_file_sentinel(tmp_path, monkeypatch):
    jid = "0123456789abcdef"
    root = tmp_path / "jobs"
    (root / jid).mkdir(parents=True)
    monkeypatch.setattr(service, "jobs_root", lambda: root)
    monkeypatch.setattr(service, "_sidecar_alive", lambda job, artifact: job == jid)
    monkeypatch.setattr(service, "_append_log", lambda *a, **kw: None)
    service._jobs.clear()
    result = service.stop_job(jid)
    assert result["stopped"] == [jid]
    assert (root / jid / ".cancel-requested").exists()


def test_reviewer_background_job_does_not_require_browser(tmp_path, monkeypatch):
    jid = "0123456789abcdef"
    root = tmp_path / "jobs"
    artifact = root / jid
    artifact.mkdir(parents=True)
    (artifact / "payload.private.json").write_text(json.dumps({"inputs": ["https://example.test/video.mp4"]}))
    monkeypatch.setattr(service, "jobs_root", lambda: root)
    monkeypatch.setattr(service, "_run_job_thread", lambda j, p, a: None)
    assert background_job.main([jid]) == 0
    assert (artifact / "sidecar.pid").exists()
    assert not (artifact / "payload.private.json").exists()
    service._jobs.clear()
