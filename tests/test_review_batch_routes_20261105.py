"""Access-control regression: a paid durable batch is never a guest endpoint."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.plugins.tools_video_review import routes, batch_queue


def _client(user):
    app=FastAPI()
    @app.middleware("http")
    async def actor(request, call_next):
        request.state.user=user
        return await call_next(request)
    app.include_router(routes.router,prefix="/api/tools/video-review")
    return TestClient(app)

PAYLOAD={
    "client_key":"synthetic-test-idempotency-key",
    "urls":["https://example.invalid/sample-1.mp4"],
    "url_names":{"https://example.invalid/sample-1.mp4":"synthetic.mp4"},
    "review_version":"vr2:"+"a"*64,
}

def test_guest_cannot_submit_or_list(monkeypatch):
    monkeypatch.setattr(batch_queue,"submit",lambda **_: (_ for _ in ()).throw(AssertionError("guest must be blocked")))
    client=_client({"username":"video-review-plugin"})
    assert client.post("/api/tools/video-review/batches",json=PAYLOAD).status_code==401
    assert client.get("/api/tools/video-review/batches").status_code==401


def test_owner_isolation(monkeypatch):
    monkeypatch.setattr(batch_queue,"enabled",lambda:True)
    monkeypatch.setattr(batch_queue,"status",lambda batch_id,owner_id: (_ for _ in ()).throw(LookupError("not yours")))
    client=_client({"username":"member","id":9})
    assert client.get("/api/tools/video-review/batches/private").status_code==404


def test_authorized_submission_uses_owner_id(monkeypatch):
    monkeypatch.setattr(batch_queue,"submit",lambda **kwargs: {"batch_id":"synthetic", "owner_id":kwargs["owner_id"]})
    client=_client({"username":"member","id":9})
    r=client.post("/api/tools/video-review/batches",json=PAYLOAD)
    assert r.status_code==200 and r.json()["owner_id"]==9


def test_feature_disabled_does_not_migrate_database(monkeypatch):
    monkeypatch.setattr(batch_queue,"enabled",lambda:False)
    monkeypatch.setattr(batch_queue,"remote_submission_enabled",lambda:False)
    monkeypatch.setattr(batch_queue,"list_own",lambda *args: (_ for _ in ()).throw(AssertionError("must not create table")))
    client=_client({"username":"member","id":9})
    assert client.get("/api/tools/video-review/batches").status_code==503
