"""Offline compatibility boundaries for Mac mini legacy XMP and staged broker."""
from datetime import date
import pytest
from fastapi import HTTPException


@pytest.mark.parametrize("role", ["client", "broker"])
def test_non_legacy_roles_cannot_modify_schema_or_schedule(monkeypatch, role):
    from backend.plugins.tools_xmp_creative import service, broker_policy, routes
    monkeypatch.setattr(broker_policy, "mode", lambda: role)
    def forbidden(*args, **kwargs):
        raise AssertionError("non-legacy role tried to write DB or register production cron")
    monkeypatch.setattr(service, "ensure_schema", forbidden)
    monkeypatch.setattr(service, "execute", forbidden)
    monkeypatch.setattr(service, "ensure_xc_settings", forbidden)
    monkeypatch.setattr(service, "recover_stale_jobs_on_startup", forbidden)
    service._ensure_tables()
    service.register_schedule_jobs()
    service.run_scheduled_crawl()
    routes._startup()
    with pytest.raises(HTTPException) as exc:
        service.crawl_videos(start_date="2026-10-21", end_date="2026-10-21")
    assert exc.value.status_code == 503
    with pytest.raises(HTTPException):
        service._make_client()
    with pytest.raises(RuntimeError, match="租约"):
        service._crawl_job_body(job_id="stub", start=date.today(), end=date.today(), folder_type=2)


def test_legacy_profile_retains_production_behavior(monkeypatch):
    from backend.plugins.tools_xmp_creative import service, broker_policy
    monkeypatch.setattr(broker_policy, "mode", lambda: "disabled")
    seen = []
    monkeypatch.setattr(service, "ensure_schema", lambda: seen.append("schema"))
    monkeypatch.setattr(service, "execute", lambda *a, **k: seen.append("execute"))
    monkeypatch.setattr(service, "fetchone", lambda *a, **k: {"id": 1})
    service._ensure_tables()
    assert "schema" in seen and "execute" in seen


def test_legacy_creation_scan_does_not_enable_new_broker_updated_time_implicitly(monkeypatch):
    from backend.plugins.tools_xmp_creative import service, broker_policy
    monkeypatch.setattr(broker_policy, "mode", lambda: "disabled")
    class Fake:
        def __init__(self):self.calls=[]
        def list_materials_page(self, **params):
            self.calls.append(params)
            return [{"user_material_id": "123", "material_id": "shared",
                     "file_url": "https://example.test/video.mp4"}]
    fake = Fake()
    rows = service._fetch_materials_by_create_date(
        fake, start=date(2026, 10, 21), end=date(2026, 10, 21))
    assert len(rows) == 1
    assert fake.calls and all("start_date_up" not in p for p in fake.calls)
