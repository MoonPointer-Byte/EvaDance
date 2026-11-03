"""macOS worker PID must be tied to the correct checkout, not just reused PID."""
from types import SimpleNamespace
from pathlib import Path
from backend import runtime_health as health


def test_supervisor_accepts_verified_cwd_for_resolved_python(monkeypatch):
    monkeypatch.setattr(health, "PROJECT_ROOT", Path("/private/TEST-eva-checkout"))
    calls=[]
    def fake(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0]=="ps":
            return SimpleNamespace(returncode=0, stdout="/opt/homebrew/python -m web.backend.worker --supervise\n")
        return SimpleNamespace(returncode=0, stdout="p123\nfcwd\nn/private/TEST-eva-checkout\n")
    monkeypatch.setattr(health.subprocess,"run", fake)
    assert health._process_matches(123, "/private/TEST-eva-checkout", "web.backend.worker", "--supervise")
    assert len(calls)==2


def test_worker_pid_wrong_checkout_is_not_accepted(monkeypatch):
    monkeypatch.setattr(health, "PROJECT_ROOT", Path("/private/TEST-eva-checkout"))
    def fake(cmd, **kwargs):
        if cmd[0]=="ps":
            return SimpleNamespace(returncode=0, stdout="/opt/homebrew/python -m web.backend.worker --supervise\n")
        return SimpleNamespace(returncode=0, stdout="p123\nfcwd\nn/private/DIFFERENT-project\n")
    monkeypatch.setattr(health.subprocess,"run",fake)
    assert not health._process_matches(123, "/private/TEST-eva-checkout", "web.backend.worker", "--supervise")


def test_unrelated_python_process_never_accepted(monkeypatch):
    monkeypatch.setattr(health, "PROJECT_ROOT", Path("/private/TEST-eva-checkout"))
    def fake(cmd, **kwargs):
        if cmd[0]=="ps":
            return SimpleNamespace(returncode=0, stdout="/opt/homebrew/python -m uvicorn backend.main:app\n")
        raise AssertionError("lsof must not be called for wrong command")
    monkeypatch.setattr(health.subprocess,"run",fake)
    assert not health._process_matches(123, "/private/TEST-eva-checkout", "web.backend.worker", "--supervise")
