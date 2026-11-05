"""End-to-end server queue tests: isolated MySQL, synthetic URLs, no model calls."""
from __future__ import annotations
from uuid import uuid4

import pytest

from backend.bootstrap import bootstrap_environment
bootstrap_environment()
from backend.db import db_conn,mysql_settings
from backend.plugins.tools_video_review import batch_queue as q

def _assert_isolated():
    cfg=mysql_settings()
    assert cfg["host"]=="127.0.0.1" and cfg["port"]==33307
    assert cfg["database"]=="eva_auth_isolated"

@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    _assert_isolated()
    monkeypatch.setattr(q,"enabled",lambda:True)
    monkeypatch.setattr(q.service,"_detached_worker_enabled",lambda:True)
    monkeypatch.setattr(q.service,"max_concurrent_jobs",lambda:4)
    monkeypatch.setattr(q.service,"list_running_job_ids",lambda:[])
    q.ensure_tables()
    # Isolated test DB only. Drop stale synthetic queue rows from prior failed tests.
    with db_conn() as c,c.cursor() as cur:
        cur.execute("DELETE p FROM vr_batch_parts p JOIN vr_batch_requests b ON p.batch_id=b.batch_id WHERE b.client_key LIKE 'batch-integration-%' OR b.client_key LIKE 'batch-ambiguous-%'")
        cur.execute("DELETE FROM vr_batch_requests WHERE client_key LIKE 'batch-integration-%' OR client_key LIKE 'batch-ambiguous-%'")
    yield
    with db_conn() as c,c.cursor() as cur:
        cur.execute("DELETE p FROM vr_batch_parts p JOIN vr_batch_requests b ON p.batch_id=b.batch_id WHERE b.client_key LIKE 'batch-integration-%' OR b.client_key LIKE 'batch-ambiguous-%'")
        cur.execute("DELETE FROM vr_batch_requests WHERE client_key LIKE 'batch-integration-%' OR client_key LIKE 'batch-ambiguous-%'")

def _submission(count,key,owner=1):
    urls=[f"https://example.invalid/videos/{i:05d}.mp4" for i in range(count)]
    opts={"review_version":"vr2:"+"a"*64,"mode":"turbo","viol_region":"general","save_to_selected_folder":True}
    return dict(owner_id=owner,client_key=key,urls=urls,
                names={u:f"file-{i}.mp4" for i,u in enumerate(urls)},options=opts)

def test_full_3786_item_manifest_is_atomic_and_idempotent(monkeypatch):
    key="batch-integration-"+uuid4().hex
    s=_submission(3786,key)
    first=q.submit(**s)
    assert first["total_items"]==3786 and first["total_parts"]==95
    assert first["parts"]=={"queued":95}
    again=q.submit(**s)
    assert again["batch_id"]==first["batch_id"]
    with pytest.raises(ValueError,match="不同素材"):
        q.submit(**{**s,"urls":s["urls"][:-1]})
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT COUNT(*) n FROM vr_batch_parts WHERE batch_id=%s",(first["batch_id"],))
        assert cur.fetchone()["n"]==95
        cur.execute("SELECT payload_json FROM vr_batch_parts WHERE batch_id=%s ORDER BY part_index DESC LIMIT 1",(first["batch_id"],))
        import json
        assert len(json.loads(cur.fetchone()["payload_json"])["urls"])==26

    assert len(q.list_own(1))>=1
    with pytest.raises(LookupError):
        q.status(first["batch_id"],999)

    # Model calls replaced by a fake worker. One server-side tick only creates
    # one worker, and the browser never has to resubmit the remaining 94.
    created=[]
    prefix=uuid4().hex[:8]
    def fake_start(p):
        created.append(p)
        return {"job_id":prefix + f"{len(created):08d}"}
    monkeypatch.setattr(q.service,"start_job",fake_start)
    monkeypatch.setattr(q.service,"get_job_status",lambda jid:{"status":"success"})
    for _ in range(95):
        q._dispatch_once()
    q._dispatch_once() # last 95th job reconciliation
    q._finalize()
    final=q.status(first["batch_id"],1)
    assert final["status"]=="success"
    assert final["parts"]=={"done":95}
    assert len(created)==95
    assert len(created[0]["urls"])==40
    assert len(created[-1]["urls"])==26
    assert created[0]["url_names"][s["urls"][0]]=="file-0.mp4"
    assert all(p.get("review_version")==s["options"]["review_version"] for p in created)
    assert all(p.get("owner_user_id")==1 for p in created)


def test_ambiguous_paid_submit_pauses_entire_batch(monkeypatch):
    key="batch-ambiguous-"+uuid4().hex
    s=_submission(81,key)
    first=q.submit(**s)
    def ambiguous(_):
        raise RuntimeError("connection lost after submitting to model")
    monkeypatch.setattr(q.service,"start_job",ambiguous)
    q._dispatch_once()
    state=q.status(first["batch_id"],1)
    assert state["status"]=="attention"
    assert state["parts"]=={"attention":1,"queued":2}
    q._dispatch_once()
    assert q.status(first["batch_id"],1)["parts"]==state["parts"]


def test_schema_does_not_mutate_other_accounts():
    with db_conn() as c,c.cursor() as cur:
        cur.execute("START TRANSACTION READ ONLY")
        cur.execute("SELECT COUNT(*) n FROM users")
        before=cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) n FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='vr_batch_requests'")
        assert cur.fetchone()["n"]==1
        cur.execute("SELECT COUNT(*) n FROM users")
        assert cur.fetchone()["n"]==before
        c.rollback()


def test_invalid_localhost_urls_rejected_before_any_database_write():
    with pytest.raises(ValueError,match="内部地址"):
        q.submit(**{**_submission(1,"batch-invalid-"+uuid4().hex),"urls":["http://127.0.0.1/private.mp4"]})


def test_ambiguous_dispatch_survives_restart_without_repeating_paid_work(monkeypatch):
    key="batch-ambiguous-"+uuid4().hex
    batch=q.submit(**_submission(80,key))
    with db_conn() as c,c.cursor() as cur:
        cur.execute("UPDATE vr_batch_parts SET status='dispatching' WHERE batch_id=%s AND part_index=0",(batch["batch_id"],))
    started=[]
    monkeypatch.setattr(q.service,"start_job",lambda payload:started.append(payload))
    q._dispatch_once()
    status=q.status(batch["batch_id"],1)
    assert status["status"]=="attention"
    assert status["parts"]=={"attention":1,"queued":1}
    assert started==[]


def test_partial_child_preserves_evidence_and_continues_remaining_batches(monkeypatch):
    key="batch-integration-"+uuid4().hex
    request=q.submit(**_submission(81,key))
    started=[]
    def fake_start(payload):
        job_id=uuid4().hex[:16]
        started.append(job_id)
        return {"job_id":job_id}
    monkeypatch.setattr(q.service,"start_job",fake_start)
    monkeypatch.setattr(q.service,"get_job_status",lambda job_id:{"status":"partial" if job_id==started[0] else "success"})
    q._dispatch_once()
    assert len(started)==1
    q._dispatch_once()
    second=q.status(request["batch_id"],1)
    assert second["status"]=="queued",second
    assert second["parts"]=={"done_partial":1,"running":1,"queued":1},second["parts"]
    # Each later child can be reviewed without re-running the partial child.
    q._dispatch_once()
    q._dispatch_once()
    q._finalize()
    end=q.status(request["batch_id"],1)
    assert end["status"]=="partial",end
    assert end["parts"]=={"done":2,"done_partial":1},end["parts"]
    assert len(started)==3
