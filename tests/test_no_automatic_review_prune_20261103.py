"""Regression: a production reboot must never delete historical reports by default."""
from backend.plugins.tools_video_review import routes as vr_routes
from backend.plugins.tools_video_review import service as vr_service
from backend import startup


def _block_destructive(monkeypatch):
    hits=[]
    def forbidden(*args, **kwargs):
        hits.append((args, kwargs))
        raise AssertionError("destructive historical review cleanup was invoked")
    monkeypatch.setattr(vr_service, "prune_video_review_workspace", forbidden)
    monkeypatch.setattr(vr_service, "purge_loadtest_jobs", forbidden)
    for name in ("ensure_vr_settings", "ensure_project_dirs", "reap_stale_running_jobs"):
        monkeypatch.setattr(vr_service, name, lambda: None)
    return hits


def test_router_startup_preserves_old_review_files(monkeypatch):
    monkeypatch.delenv("EVA_ALLOW_STARTUP_WORKSPACE_PRUNE", raising=False)
    hits=_block_destructive(monkeypatch)
    vr_routes._startup()
    assert hits == []


def test_async_backend_startup_preserves_old_review_files(monkeypatch):
    monkeypatch.delenv("EVA_ALLOW_STARTUP_WORKSPACE_PRUNE", raising=False)
    hits=_block_destructive(monkeypatch)
    targets=dict(startup._steps())
    assert targets["video_review_workspace"]()=={"skipped":True}
    assert targets["video_review_loadtest_cleanup"]()=={"skipped":True}
    assert hits == []
