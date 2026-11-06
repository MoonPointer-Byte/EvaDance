"""Integration tests against the isolated 127.0.0.1:33307 MySQL only."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from backend.db import db_conn, mysql_settings
from backend.plugins.tools_xmp_creative.central_catalog_writer import publish_in_transaction
from backend.plugins.tools_xmp_creative import legacy_owner


@pytest.fixture(scope="module")
def isolated_catalog():
    from backend.bootstrap import bootstrap_environment
    bootstrap_environment()
    cfg = mysql_settings()
    assert (cfg["host"], int(cfg["port"]), cfg["database"]) == (
        "127.0.0.1", 33307, "eva_auth_isolated"
    ), "Refuse test outside an isolated MySQL instance"
    with db_conn() as c,c.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS xc_material_catalog(
                material_key CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
                folder_type TINYINT NOT NULL,
                material_id VARCHAR(64) NOT NULL DEFAULT '',
                local_id VARCHAR(64) NOT NULL DEFAULT '',
                name VARCHAR(512) NOT NULL DEFAULT '',
                folder_id BIGINT NULL,
                folder_name VARCHAR(512) NOT NULL DEFAULT '',
                designer VARCHAR(255) NOT NULL DEFAULT '',
                tags VARCHAR(512) NOT NULL DEFAULT '',
                video_url TEXT,
                media_ref_kind VARCHAR(32) NOT NULL DEFAULT 'empty',
                material_type VARCHAR(16) NOT NULL DEFAULT 'video',
                created_time DATETIME NOT NULL,
                updated_time DATETIME NULL,
                is_deleted TINYINT NOT NULL DEFAULT 0,
                snapshot_at DATETIME NOT NULL,
                INDEX idx_local(folder_type,local_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """)
    yield
    with db_conn() as c,c.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS xc_material_catalog")


def sample(lid: int, *, name="new.mp4", kind="video"):
    return {
        "id": 1000 + lid, "local_id": lid, "name": name,
        "folder_id": 312, "folder_name": "test-folder", "designer": "tester",
        "tags": "test", "video_url": "https://example.invalid/test.mp4",
        "media_ref_kind": "remote_url", "material_type": kind,
        "created_time": "2026-11-04 14:40:05",
        "updated_time": "2026-11-04 14:42:07",
        "is_deleted": 0,
    }


def test_catalog_upsert_preserves_old_keys_and_is_idempotent(isolated_catalog):
    with db_conn() as c,c.cursor() as cur:
        cur.execute(
            """INSERT INTO xc_material_catalog
               (material_key,folder_type,material_id,local_id,name,created_time,snapshot_at)
               VALUES(%s,2,'old-material','111','old.mp4','2026-11-03','2026-11-03')""",
            ("a"*64,),
        )
        count = publish_in_transaction(cur, [sample(111),sample(222),sample(333,kind="playable")],folder_type=2)
        assert count == 2
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT material_key,material_id,name,folder_type FROM xc_material_catalog WHERE local_id='111'")
        original = cur.fetchone()
        assert original["material_key"] == "a"*64
        assert original["name"] == "new.mp4"
        cur.execute("SELECT COUNT(*) AS n,MAX(snapshot_at) AS latest FROM xc_material_catalog")
        value=cur.fetchone()
        assert value["n"] == 2
        assert value["latest"].year >= 2026
        assert publish_in_transaction(cur, [sample(111),sample(222)], folder_type=2)==2
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM xc_material_catalog")
        assert cur.fetchone()["n"] == 2


def test_atomic_rollback_when_catalog_publication_fails(isolated_catalog):
    try:
        with db_conn() as c,c.cursor() as cur:
            publish_in_transaction(cur,[sample(444)],folder_type=2)
            raise RuntimeError("file finalization failed after SQL upsert")
    except RuntimeError:
        pass
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM xc_material_catalog WHERE local_id='444'")
        assert cur.fetchone()["n"] == 0


def test_incomplete_video_refuses_to_publish(isolated_catalog):
    bad = sample(555)
    bad["created_time"] = ""
    with pytest.raises(ValueError,match="created_time"):
        with db_conn() as c,c.cursor() as cur:
            publish_in_transaction(cur,[sample(556),bad],folder_type=2)
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM xc_material_catalog WHERE local_id IN ('555','556')")
        assert cur.fetchone()["n"] == 0


def test_personal_folder_never_enters_company_catalog(isolated_catalog):
    with db_conn() as c,c.cursor() as cur:
        assert publish_in_transaction(cur,[sample(707)],folder_type=1)==0
    with db_conn() as c,c.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM xc_material_catalog WHERE local_id='707'")
        assert cur.fetchone()["n"] == 0


def test_legacy_job_done_and_catalog_are_one_transaction(isolated_catalog, monkeypatch, tmp_path):
    """A failed artifact finalization rolls back BOTH the new index and DONE."""
    import uuid
    monkeypatch.setattr(legacy_owner, "require_legacy_owner", lambda: None)
    job_id = str(uuid.uuid4())
    with db_conn() as c,c.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS xc_jobs(
                     job_id VARCHAR(36) PRIMARY KEY,status VARCHAR(32) NOT NULL
                     ) ENGINE=InnoDB""")
        cur.execute("INSERT INTO xc_jobs(job_id,status) VALUES(%s,'running')", (job_id,))
    fd=os.open(str(tmp_path/"lease.lock"),os.O_CREAT|os.O_RDWR,0o600)
    lease=legacy_owner.LegacyLease(fd)
    try:
        with pytest.raises(RuntimeError,match="simulated"):
            lease.complete(
                "UPDATE xc_jobs SET status='done' WHERE job_id=%s AND status='running'",
                (job_id,), "test-scope",
                db_prepare=lambda cur:publish_in_transaction(cur,[sample(899)],
                                                                folder_type=2),
                prepare=lambda:(_ for _ in ()).throw(RuntimeError("simulated artifact failure")),
            )
        with db_conn() as c,c.cursor() as cur:
            cur.execute("SELECT status FROM xc_jobs WHERE job_id=%s",(job_id,))
            assert cur.fetchone()["status"]=="running"
            cur.execute("SELECT COUNT(*) n FROM xc_material_catalog WHERE local_id='899'")
            assert cur.fetchone()["n"]==0
    finally:
        lease.close()
        with db_conn() as c,c.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS xc_jobs")


def test_older_backfill_does_not_override_newer_metadata(isolated_catalog):
    """A later-day catalog update wins over a preceding day's backfill."""
    with db_conn() as c,c.cursor() as cur:
        cur.execute(
            """INSERT INTO xc_material_catalog
               (material_key,folder_type,material_id,local_id,name,
                created_time,updated_time,snapshot_at)
               VALUES(%s,2,'newer','888','newer-1105.mp4',
                      '2026-11-04 14:40:05','2026-11-05 09:25:00',
                      '2026-11-06 09:30:00')""",
            ("b"*64,),
        )
        assert publish_in_transaction(cur,[sample(888, name="older-1104.mp4")],
                                      folder_type=2)==1
    with db_conn() as c,c.cursor() as cur:
        cur.execute(
            "SELECT material_key,name,updated_time,snapshot_at "
            "FROM xc_material_catalog WHERE local_id='888'"
        )
        result=cur.fetchone()
        assert result["material_key"]=="b"*64
        assert result["name"]=="newer-1105.mp4"
        assert str(result["updated_time"]).startswith("2026-11-05")
        assert str(result["snapshot_at"]).startswith("2026-11-06 09:30:00")
