"""The live EVA API must dispatch approved colleagues' XMP sync through one broker.

No paid API, production DB, network, or real scheduler is touched.
"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.plugins.tools_xmp_creative import broker_app, central_sync, service


def test_central_broker_crawl_accepts_approved_user_but_not_admin_only(monkeypatch):
    requests = []

    def fake_crawl(**kwargs):
        requests.append(kwargs)
        return {"job_id": "TEST-single-owner-task", "status": "running"}

    monkeypatch.setattr(broker_app, "gate_ready", lambda: None)
    monkeypatch.setattr(service, "crawl_videos", fake_crawl)
    state = {"permissions": ["tools.xmp-creative"]}
    app = broker_app.create_app(
        session_resolver=lambda token: {"id": 7, "permissions": state["permissions"], "is_admin": False},
        start_scheduler=False,
    )
    with TestClient(app) as c:
        payload = {"start_date": "2026-10-29", "end_date": "2026-10-30"}
        r = c.post("/api/tools/xmp-creative/crawl", json=payload, cookies={"evadance_session": "TEST-session"})
        assert r.status_code == 200
        assert r.json()["job_id"] == "TEST-single-owner-task"
        assert requests == [dict(start_date="2026-10-29",end_date="2026-10-30",
                                 folder_type=None,folder_ids=None,video_only=False,
                                 folder_name_contains=None,background=True)]
        state["permissions"] = ["eva.account.manage"]
        r = c.post("/api/tools/xmp-creative/crawl", json=payload, cookies={"evadance_session": "TEST-session"})
        assert r.status_code == 403
        assert len(requests) == 1


def test_manual_sync_never_forwards_session_over_plaintext_lan(monkeypatch):
    monkeypatch.setenv("XMP_CENTRAL_SYNC_BASE_URL", "http://172.16.196.112:8000")
    with pytest.raises(HTTPException) as err:
        central_sync.central_base()
    assert err.value.status_code == 503
    assert "HTTPS" in err.value.detail


def test_manual_sync_forwards_to_verified_https_broker(monkeypatch, tmp_path):
    from backend.auth.service import SESSION_COOKIE
    cert = tmp_path / "test-only-ca.pem"
    cert.write_text("TEST certificate placeholder")
    monkeypatch.setenv("XMP_CENTRAL_SYNC_BASE_URL", "https://xmp-broker.example.invalid:15443")
    monkeypatch.setenv("XMP_BROKER_CA_FILE", str(cert))
    calls = []
    class FakeSession:
        def post(self, url, **kw):
            calls.append((url, kw))
            return SimpleNamespace(status_code=200, json=lambda:{"job_id":"TEST-job"})
    monkeypatch.setattr("backend.integrations.direct_session.direct_session", lambda: FakeSession())
    request = SimpleNamespace(cookies={SESSION_COOKIE:"TEST-cookie"}, headers={})
    result = central_sync.dispatch(request, {"start_date":"2026-10-30","end_date":"2026-10-30"})
    assert result["job_id"] == "TEST-job" and result["central_sync"] is True
    url,kw = calls[0]
    assert url.endswith("/api/tools/xmp-creative/crawl")
    assert kw["verify"] == str(cert)
    assert kw["allow_redirects"] is False
    assert kw["cookies"][SESSION_COOKIE] == "TEST-cookie"
    assert kw["headers"]["X-EVA-XMP-Sync-Hop"] == "1"


def test_broker_unapproved_control_row_blocks_readiness(monkeypatch):
    from backend.plugins.tools_xmp_creative import broker_policy, sync_lease
    monkeypatch.setattr(broker_policy, "require_owner", lambda: None)
    monkeypatch.setattr(broker_policy, "node", lambda: "TEST-node")
    monkeypatch.setattr(broker_policy, "host", lambda: "TEST-host")
    monkeypatch.setattr(sync_lease, "controller",
                        lambda: SimpleNamespace(check_owner=lambda node, host:
                                               {"enabled": 0, "gate_revision":1}))
    with pytest.raises(RuntimeError, match="未启用"):
        broker_app.gate_ready()
