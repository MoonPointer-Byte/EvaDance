"""Integration tests against *isolated* MySQL 127.0.0.1:33307 only.

Never calls real XMP API. This fixture refuses all non-isolated databases.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.db import db_conn, mysql_settings
from backend.plugins.tools_xmp_creative import central_queue as q
from backend.plugins.tools_xmp_creative import routes, service


@pytest.fixture(scope="module")
def isolated_schema():
    from backend.bootstrap import bootstrap_environment
    bootstrap_environment()
    config = mysql_settings()
    assert (config["host"], int(config["port"]), config["database"]) == (
        "127.0.0.1", 33307, "eva_auth_isolated"
    ), "Refuse XMP queue test against anything except the isolated database"
    with db_conn() as c, c.cursor() as cur:
        cur.execute(
            """CREATE TABLE IF NOT EXISTS xc_jobs(
               job_id VARCHAR(36) PRIMARY KEY, status VARCHAR(32) NOT NULL,
               item_count INT DEFAULT 0,error_summary TEXT NULL
            ) ENGINE=InnoDB"""
        )
        cur.execute(q.CREATE_TABLE)
        cur.execute("SELECT COUNT(*) AS n FROM xc_jobs WHERE status='running'")
        assert cur.fetchone()["n"] == 0
    yield
    # Only this fixture runs the two synthetic tables; clean up after itself.
    with db_conn() as c,c.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS xc_sync_requests")
        cur.execute("DROP TABLE IF EXISTS xc_jobs")


@pytest.fixture
def no_xmp_network(monkeypatch, isolated_schema):
    monkeypatch.setenv("EVA_XMP_CENTRAL_QUEUE_WORKER", "1")
    from backend.plugins.tools_xmp_creative import broker_policy
    monkeypatch.setattr(broker_policy, "mode", lambda: "legacy")
    monkeypatch.setattr(broker_policy, "require_owner", lambda: None)
    return monkeypatch


def user(uid=101):
    return {"id": uid, "permissions": ["tools.xmp-creative"], "status": 1}


def payload():
    return {"start_date": "2026-11-02", "end_date": "2026-11-02",
            "folder_type": 2, "folder_ids": [12345]}


def test_missing_and_fake_session_fail_without_database_write():
    with pytest.raises(HTTPException) as exc:
        q._verified_user(None)
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException) as exc:
        q._verified_user({"id": 9, "permissions": []})
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        q._verified_user({**user(), "auth_source": "local_dev"})
    assert exc.value.status_code == 403


def test_invalid_scope_fail_closed():
    for bad in (
        {"start_date": "2026-11-02"},
        {"start_date": "2026-11-04", "end_date": "2026-11-01"},
        {"start_date": "2099-01-01", "end_date": "2099-01-01"},
        {"folder_ids": [-3]},
        {"folder_ids": [0]},
        {"start_date": "2026-01-01", "end_date": "2026-11-02"},
        {"folder_type": 9, "folder_ids": [1]},
        {},
    ):
        with pytest.raises(HTTPException) as exc:
            q._payload(bad)
        assert exc.value.status_code == 422


def test_same_request_is_queued_once_and_claimed_centrally(no_xmp_network):
    a = q.submit(user(101), payload())
    b = q.submit(user(202), payload())
    assert a["status"] == "queued" and a["central_sync"]
    assert b["job_id"] == a["job_id"] and b["deduplicated"]
    assert q.get_request(a["job_id"])["status"] == "queued"
    assert any(x["job_id"] == a["job_id"] for x in q.list_requests())

    # A running scheduled job prevents manually queued requests from starting.
    blocker = str(uuid.uuid4())
    with db_conn() as c,c.cursor() as cur:
        cur.execute("INSERT INTO xc_jobs(job_id,status) VALUES(%s,'running')", (blocker,))
    assert q.dispatch_next() is None
    assert q.get_request(a["job_id"])["status"] == "queued"
    with db_conn() as c,c.cursor() as cur:
        cur.execute("DELETE FROM xc_jobs WHERE job_id=%s", (blocker,))

    calls = []
    def fake_crawl(**kwargs):
        calls.append(kwargs)
        with db_conn() as c,c.cursor() as cur:
            cur.execute("INSERT INTO xc_jobs(job_id,status,item_count) VALUES(%s,'running',0)",
                        (kwargs["job_id"],))
        return {"job_id": kwargs["job_id"], "status": "running"}

    no_xmp_network.setattr(service, "crawl_videos", fake_crawl)
    q.dispatch_next()
    assert len(calls) == 1
    assert calls[0]["job_id"] == a["job_id"]
    assert calls[0]["folder_ids"] == [12345]
    assert q.get_request(a["job_id"])["status"] == "running"
    with db_conn() as c,c.cursor() as cur:
        cur.execute("UPDATE xc_jobs SET status='done',item_count=37 WHERE job_id=%s",
                    (a["job_id"],))
    q._finalize_completed()
    completed=q.get_request(a["job_id"])
    assert completed["status"] == "done" and completed["item_count"] == 37
    assert completed["result_job_id"] == a["job_id"]
    # Completed requests must no longer block a new manual refresh.
    fresh = q.submit(user(101), payload())
    assert fresh["job_id"] != a["job_id"]
    assert fresh["deduplicated"] is False


def test_scheduled_sync_uses_same_queue_and_has_priority(no_xmp_network):
    # A new daily request must take priority over an older pending manual job.
    scheduled = q.enqueue_scheduled({
        "start_date": "2026-10-18", "end_date": "2026-10-18",
        "folder_type": 2,
    })
    repeat = q.enqueue_scheduled({
        "start_date": "2026-10-18", "end_date": "2026-10-18",
        "folder_type": 2,
    })
    assert repeat["job_id"] == scheduled["job_id"]
    assert repeat["deduplicated"] is True
    calls = []
    def fake_crawl(**kwargs):
        calls.append(kwargs)
        with db_conn() as c,c.cursor() as cur:
            cur.execute("INSERT INTO xc_jobs(job_id,status,item_count) VALUES(%s,'done',18)",
                        (kwargs["job_id"],))
        return {"job_id":kwargs["job_id"]}
    no_xmp_network.setattr(service, "crawl_videos", fake_crawl)
    q.dispatch_next()
    assert calls and calls[0]["job_id"] == scheduled["job_id"]
    q._finalize_completed()
    assert q.get_request(scheduled["job_id"])["status"] == "done"


def test_owner_crash_reconciles_created_job_without_duplicate(no_xmp_network):
    req = q.submit(user(303), {"start_date": "2026-10-20",
                               "end_date": "2026-10-20", "folder_type": 2})
    with db_conn() as c,c.cursor() as cur:
        cur.execute(
            "UPDATE xc_sync_requests SET status='dispatching', claimed_at=NOW() WHERE request_id=%s",
            (req["job_id"],),
        )
        cur.execute("INSERT INTO xc_jobs(job_id,status,item_count) VALUES(%s,'done',51)",
                    (req["job_id"],))
    q._finalize_completed()
    got=q.get_request(req["job_id"])
    assert got["status"]=="done" and got["item_count"] == 51


def test_route_submits_to_queue_without_http_broker_or_crawling(no_xmp_network):
    captured=[]
    no_xmp_network.setattr(q, "submit", lambda identity, data:
        (captured.append((identity,data)) or
         {"ok": True, "job_id": "test-queue", "status": "queued"}))
    no_xmp_network.setattr(service, "crawl_videos",
                           lambda **kwargs: pytest.fail("Client must never crawl XMP"))
    request=SimpleNamespace(state=SimpleNamespace(user=user(407)),cookies={},headers={})
    body=routes.CrawlRequest(**payload())
    result=asyncio.run(routes.crawl(body,request))
    assert result["job_id"]=="test-queue"
    assert captured[0][0]["id"]==407
    assert captured[0][1]["folder_ids"]==[12345]
