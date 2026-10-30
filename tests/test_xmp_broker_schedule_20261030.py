"""XMP 07:00 cron exists only in the approved standalone broker.

All service and database operations are mocked; no production scheduler is touched.
"""
from fastapi.testclient import TestClient
from backend.plugins.tools_xmp_creative import service, broker_policy, broker_app


def test_only_designated_broker_registers_0700(monkeypatch):
    calls = []
    monkeypatch.setattr(broker_policy, "require_owner", lambda: None)
    monkeypatch.setattr(service, "_ensure_tables", lambda: None)
    monkeypatch.setattr(service, "ensure_xc_settings", lambda: {
        "schedule_enabled": True, "schedule_cron": "0 7 * * *",
        "schedule_lookback_days": 2,
    })
    from backend.services import job_scheduler
    monkeypatch.setattr(job_scheduler, "upsert_cron_job",
                        lambda job_id, fn, cron: calls.append((job_id, fn, cron)))
    monkeypatch.setenv("XMP_SERVICE_MODE", "broker")
    monkeypatch.setenv("XMP_SYNC_SCHEDULE_ENABLED", "1")
    service.register_schedule_jobs()
    assert len(calls) == 1
    assert calls[0][0] == "xc_daily_crawl" and calls[0][1] is service.run_scheduled_crawl
    assert calls[0][2] == "0 7 * * *"
    monkeypatch.setenv("XMP_SERVICE_MODE", "client")
    service.register_schedule_jobs()
    assert len(calls) == 1


def test_broker_lifespan_registers_exactly_one_schedule_and_removes_on_exit(monkeypatch):
    events = []
    monkeypatch.setattr(broker_app, "gate_ready", lambda: events.append("gate_ready"))
    monkeypatch.setattr(service, "register_schedule_jobs", lambda: events.append("registered"))
    from backend.services import job_scheduler
    monkeypatch.setattr(job_scheduler, "remove_job", lambda job_id: events.append("removed:" + job_id))
    with TestClient(broker_app.create_app(start_scheduler=True)) as c:
        assert c.get("/api/health/live").json()["ready"] is True
        assert events == ["gate_ready", "registered"]
    assert events[-1] == "removed:xc_daily_crawl"


def test_unready_broker_does_not_register_a_schedule(monkeypatch):
    events = []
    def blocked(): raise RuntimeError("TEST: control row is disabled")
    monkeypatch.setattr(broker_app, "gate_ready", blocked)
    monkeypatch.setattr(service, "register_schedule_jobs", lambda: events.append("must-not-register"))
    from backend.services import job_scheduler
    monkeypatch.setattr(job_scheduler, "remove_job", lambda job_id: events.append("removed:" + job_id))
    with TestClient(broker_app.create_app(start_scheduler=True)) as c:
        assert c.get("/api/health/live").json()["ready"] is False
    assert "must-not-register" not in events
