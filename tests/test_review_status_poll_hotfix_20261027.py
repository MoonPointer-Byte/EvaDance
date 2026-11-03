"""Fast read-only job progress endpoint and owner isolation, never starts Gemini."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.plugins.tools_video_review import routes, service


def request(user=None, headers=None):
    return SimpleNamespace(state=SimpleNamespace(user=user or {}), headers=headers or {})


def test_lightweight_status_avoids_logs_and_schema(monkeypatch):
    sql = []
    def fetch(sql_text, params):
        sql.append(sql_text)
        assert params == ("example-id",)
        return {"job_id": "example-id", "status": "running", "owner_user_id": 12}
    monkeypatch.setattr(service, "fetchone", fetch)
    monkeypatch.setattr(service, "_ensure_tables",
                        lambda: pytest.fail("status GET attempted schema operations"))
    monkeypatch.setattr(service, "get_job",
                        lambda x: pytest.fail("status GET loaded report/logs"))
    response = service.get_job_status("example-id")
    assert response["status"] == "running"
    assert "SELECT job_id, status, owner_user_id" in sql[0]


def test_job_status_requires_owner_and_returns_only_status(monkeypatch):
    monkeypatch.setattr(routes.svc, "get_job_status",
                        lambda _: {"ok": True, "job_id": "j1",
                                   "status": "running", "owner_user_id": 17})
    result = routes.job_status("j1", request({"id": 17, "permissions": ["tools.video-review"]}))
    assert result == {"ok": True, "job_id": "j1", "status": "running"}
    for user in ({"id": 18, "permissions": ["tools.video-review"]}, {}):
        with pytest.raises(HTTPException) as err:
            routes.job_status("j1", request(user))
        assert err.value.status_code == 403


def test_guest_without_capability_not_allowed(monkeypatch):
    monkeypatch.setattr(routes.svc, "get_job_status",
                        lambda _: {"ok": True, "job_id": "j2",
                                   "status": "running", "owner_user_id": None})
    from backend.integrations.video_review import submissions
    monkeypatch.setattr(submissions, "authorizes_guest_job", lambda *args: False)
    with pytest.raises(HTTPException) as err:
        routes.job_status("j2", request({"username": "video-review-plugin"}))
    assert err.value.status_code == 403


def test_unknown_job_returns_404(monkeypatch):
    monkeypatch.setattr(routes.svc, "get_job_status",
                        lambda _: (_ for _ in ()).throw(RuntimeError("not found")))
    with pytest.raises(HTTPException) as err:
        routes.job_status("nope", request({"id": 17}))
    assert err.value.status_code == 404

def test_guest_with_scoped_capability_can_poll(monkeypatch):
    monkeypatch.setattr(routes.svc, "get_job_status",
                        lambda _: {"ok": True, "job_id": "guest-j",
                                   "status": "partial", "owner_user_id": None})
    from backend.integrations.video_review import submissions
    monkeypatch.setattr(submissions, "authorizes_guest_job",
                        lambda _root, token, job: token == "guest-secret" and job == "guest-j")
    guest = request({"username": "video-review-plugin"},
                    {"x-eva-review-request-id": "guest-secret"})
    assert routes.job_status("guest-j", guest)["status"] == "partial"
    assert set(routes.job_status("guest-j", guest)) == {"ok", "job_id", "status"}
