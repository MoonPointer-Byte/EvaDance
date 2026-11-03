"""Single-owner legacy XMP bridge regression; never calls company XMP API."""
import os
import socket
from pathlib import Path
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from backend.plugins.tools_xmp_creative import broker_policy, legacy_owner, service, sync_lease


def configure(monkeypatch, root):
    monkeypatch.setenv("XMP_SERVICE_MODE", "legacy")
    monkeypatch.setenv("EVA_XMP_LEGACY_SINGLE_OWNER", "1")
    monkeypatch.setenv("XMP_LEGACY_OWNER_HOST", socket.gethostname())
    monkeypatch.setenv("XMP_SERVICE_NODE_ID", "TEST-approved-macmini")
    monkeypatch.setenv("XMP_BROKER_DATA_DIR", str(root))
    monkeypatch.setenv("XMP_SYNC_SCHEDULE_ENABLED", "1")
    monkeypatch.setattr(legacy_owner, "mysql_settings",
                        lambda: {"host": "127.0.0.1", "port": 3306})


def test_legacy_owner_explicit_and_local_only(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path)
    assert broker_policy.mode() == "legacy"
    broker_policy.require_owner()
    monkeypatch.delenv("EVA_XMP_LEGACY_SINGLE_OWNER")
    with pytest.raises(HTTPException):
        broker_policy.require_owner()
    monkeypatch.setenv("EVA_XMP_LEGACY_SINGLE_OWNER", "1")
    monkeypatch.setenv("XMP_LEGACY_OWNER_HOST", "TEST-wrong-machine")
    with pytest.raises(HTTPException):
        broker_policy.require_owner()


def test_remote_db_never_owns_legacy_sync(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path)
    monkeypatch.setattr(legacy_owner, "mysql_settings",
                        lambda: {"host": "172.16.196.112", "port": 3306})
    with pytest.raises(HTTPException, match="本机 MySQL"):
        broker_policy.require_owner()


def test_single_host_flock_rejects_second_job(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path)
    controller = sync_lease.controller()
    first = controller.acquire("test",socket.gethostname(),heartbeat=False)
    try:
        with pytest.raises(RuntimeError, match="重复抓取"):
            controller.acquire("test",socket.gethostname(),heartbeat=False)
        with first.scope():
            assert sync_lease.active() is first
            first.publish(lambda: 23) == 23
    finally:
        first.close()
    second = controller.acquire("test",socket.gethostname(),heartbeat=False)
    second.close()


def test_schedule_owner_is_0700(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path)
    events=[]
    from backend.services import job_scheduler
    monkeypatch.setattr(service, "_ensure_tables", lambda: None)
    monkeypatch.setattr(service, "ensure_xc_settings",lambda: {
        "schedule_enabled": True, "schedule_cron": "0 7 * * *"
    })
    monkeypatch.setattr(job_scheduler,"upsert_cron_job",
                        lambda ident,fn,cron:events.append((ident,fn,cron)))
    service.register_schedule_jobs()
    assert events == [("xc_daily_crawl",service.run_scheduled_crawl,"0 7 * * *")]
    monkeypatch.setenv("XMP_SERVICE_MODE","client")
    service.register_schedule_jobs()
    assert len(events)==1


def test_legacy_watermark_reads_existing_file(monkeypatch,tmp_path):
    configure(monkeypatch,tmp_path)
    (tmp_path / "last-complete-TEST.json").write_text('{"updated_through":"2026-11-02"}')
    lease = sync_lease.controller().acquire("test",socket.gethostname(),heartbeat=False)
    try:
        assert lease.watermark("TEST")==date(2026,11,2)
        assert lease.watermark("NOFILE") is None
    finally:lease.close()


def test_isolated_database_port_requires_explicit_nonproduction_opt_in(monkeypatch,tmp_path):
    configure(monkeypatch,tmp_path)
    monkeypatch.setattr(legacy_owner,"mysql_settings",
                        lambda:{"host":"127.0.0.1","port":13375})
    with pytest.raises(HTTPException):
        broker_policy.require_owner()
    monkeypatch.setenv("EVA_ENV","development")
    monkeypatch.setenv("EVA_XMP_TEST_MYSQL_PORT","13375")
    broker_policy.require_owner()
    monkeypatch.setenv("EVA_ENV","production")
    with pytest.raises(HTTPException):
        broker_policy.require_owner()
