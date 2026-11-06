"""No-paid-call tests for colleague central-index candidates via Mac mini batch worker.

Uses ONLY the isolated MySQL on 127.0.0.1:33307. All official XMP/model
calls are replaced by fakes, even when a test unexpectedly reaches the code.
"""
from __future__ import annotations

from uuid import uuid4
import pytest

from backend.bootstrap import bootstrap_environment
bootstrap_environment()
from backend.db import db_conn,mysql_settings
from backend.plugins.tools_video_review import batch_queue as q


@pytest.fixture(autouse=True)
def isolation(monkeypatch):
    s=mysql_settings()
    assert s["host"]=="127.0.0.1" and s["port"]==33307
    assert s["database"]=="eva_auth_isolated"
    monkeypatch.setattr(q.service,"_detached_worker_enabled",lambda:True)
    monkeypatch.setattr(q.service,"max_concurrent_jobs",lambda:4)
    monkeypatch.setattr(q.service,"list_running_job_ids",lambda:[])
    # Explicitly no running paid jobs, no external API and no production DB.
    with db_conn() as c,c.cursor() as cur:
        cur.execute("DELETE p FROM vr_batch_parts p JOIN vr_batch_requests b ON p.batch_id=b.batch_id WHERE b.client_key LIKE 'test-catalog-%'")
        cur.execute("DELETE FROM vr_batch_requests WHERE client_key LIKE 'test-catalog-%'")
    yield
    with db_conn() as c,c.cursor() as cur:
        cur.execute("DELETE p FROM vr_batch_parts p JOIN vr_batch_requests b ON p.batch_id=b.batch_id WHERE b.client_key LIKE 'test-catalog-%'")
        cur.execute("DELETE FROM vr_batch_requests WHERE client_key LIKE 'test-catalog-%'")


def sample(n=3):
    urls=[f"https://cdn.example.invalid/video/{i}.mp4" for i in range(n)]
    hints=[{"local_id":str(700000+i),"original_filename":f"episode-{i}.mp4","video_url":u}
           for i,u in enumerate(urls)]
    opts={"review_version":"vr2:"+"b"*64,"mode":"turbo","viol_region":"general"}
    names={u:f"episode-{i}.mp4" for i,u in enumerate(urls)}
    return dict(owner_id=1,client_key="test-catalog-"+uuid4().hex,urls=urls,
                names=names,options=opts,candidates=hints)


def fake_catalog(ids):
    return {"ok":True,"items":[{"local_id":lid,"original_filename":f"episode-{int(lid)-700000}.mp4",
             "video_url":f"https://cdn.example.invalid/video/{int(lid)-700000}.mp4"}
             for lid in ids],"ambiguous":[],"not_found":[]}


def fake_official(ids,user,force=False):
    assert force is True
    assert "tools.xmp-creative" in user["permissions"]
    return {"ok":True,"items":[{"local_id":lid,"original_filename":f"episode-{int(lid)-700000}.mp4",
            "video_url":f"https://cdn.example.invalid/video/{int(lid)-700000}.mp4",
            "url_status":"ready"} for lid in ids]}


def fake_user(_,row):
    return {"id":row["id"],"username":"synthetic-reviewer",
            "permissions":["tools.xmp-creative","tools.video-review"]}


def test_client_enqueue_no_local_worker_or_xmp(monkeypatch):
    monkeypatch.setattr(q,"enabled",lambda:False)
    monkeypatch.setattr(q,"remote_submission_enabled",lambda:True)
    monkeypatch.setattr(q,"_create_tables",lambda:pytest.fail("client must never migrate schema"))
    req=sample(81)
    result=q.submit(**req)
    assert result["total_items"]==81
    assert result["total_parts"]==3
    assert result["parts"]=={"queued":3}
    assert q.submit(**req)["batch_id"]==result["batch_id"]
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT payload_json FROM vr_batch_parts WHERE batch_id=%s ORDER BY part_index LIMIT 1",
                    (result["batch_id"],))
        import json
        p=json.loads(cur.fetchone()["payload_json"])
        assert len(p["catalog_candidates"])==40
        assert p["catalog_candidates"][0]["local_id"]=="700000"
    tampered={**req,"candidates":[*req["candidates"]]}
    tampered["candidates"][0]={**tampered["candidates"][0],"original_filename":"another.mp4"}
    with pytest.raises(ValueError,match="不同素材"):
        q.submit(**tampered)


def test_central_worker_verified_before_model(monkeypatch):
    monkeypatch.setattr(q,"enabled",lambda:True)
    monkeypatch.setattr(q,"remote_submission_enabled",lambda:False)
    from backend.auth import service as auth
    from backend.plugins.tools_xmp_creative import materials,catalog_read
    monkeypatch.setattr(auth,"public_user",fake_user)
    monkeypatch.setattr(catalog_read,"lookup_by_local_ids",fake_catalog)
    called=[]
    monkeypatch.setattr(materials,"resolve",lambda ids,user,force: (called.append(("xmp",len(ids))) or fake_official(ids,user,force)))
    model=[]
    monkeypatch.setattr(q.service,"start_job",lambda body: (model.append(body) or {"job_id":"synthetic-review-"+uuid4().hex[:10]}))
    req=sample(3)
    first=q.submit(**req)
    q._dispatch_once()
    assert called==[("xmp",3)]
    assert len(model)==1
    assert len(model[0]["materials"])==3
    assert all(row["metadata_source"]=="central_catalog" for row in model[0]["materials"])
    assert q.status(first["batch_id"],1)["parts"]=={"running":1}


def test_failed_live_xmp_check_never_bills(monkeypatch):
    monkeypatch.setattr(q,"enabled",lambda:True)
    from backend.auth import service as auth
    from backend.plugins.tools_xmp_creative import materials,catalog_read
    monkeypatch.setattr(auth,"public_user",fake_user)
    monkeypatch.setattr(catalog_read,"lookup_by_local_ids",fake_catalog)
    from fastapi import HTTPException
    monkeypatch.setattr(materials,"resolve",lambda ids,user,force: (_ for _ in ()).throw(HTTPException(503,"XMP unavailable")))
    model=[]
    monkeypatch.setattr(q.service,"start_job",lambda body:model.append(body))
    first=q.submit(**sample(2))
    q._dispatch_once()
    assert model==[]
    out=q.status(first["batch_id"],1)
    assert out["status"]=="attention"
    assert out["parts"]=={"attention":1}


def test_revoked_xmp_permission_never_calls_api_or_model(monkeypatch):
    monkeypatch.setattr(q,"enabled",lambda:True)
    from backend.auth import service as auth
    from backend.plugins.tools_xmp_creative import materials
    monkeypatch.setattr(auth,"public_user",lambda c,row:{"id":row["id"],"permissions":["tools.video-review"]})
    monkeypatch.setattr(materials,"resolve",lambda *_a,**_k:pytest.fail("revoked user must not call XMP"))
    model=[]
    monkeypatch.setattr(q.service,"start_job",lambda body:model.append(body))
    first=q.submit(**sample(1))
    q._dispatch_once()
    assert model==[]
    assert q.status(first["batch_id"],1)["status"]=="attention"
