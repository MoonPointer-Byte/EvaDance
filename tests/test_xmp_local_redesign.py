"""Local-only XMP redesign regression tests; do not connect to company MySQL."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from backend.plugins.tools_xmp_creative import catalog_read, catalog_routes, routes, central_sync
from backend.plugins.tools_video_review import review_registry

VERSION = "vr2:" + "f" * 64
SCOPE = "a" * 64


def identity(lid="12345"):
    return dict(platform="xmp", metadata_source="xmp_api", metadata_scope=SCOPE,
                local_id=lid, md5_file_id="b" * 32, original_filename="scene.mp4",
                asset_key="xmp:test-" + lid, video_url="https://example.com/" + lid + ".mp4")


def app():
    api = FastAPI()
    api.include_router(routes.router, prefix="/api/tools/xmp-creative")

    @api.middleware("http")
    async def fake_login(request: Request, next_call):
        mode = request.headers.get("x-role", "approved")
        request.state.user = {
            "id": 42, "is_admin": mode == "admin",
            "permissions": ["tools.xmp-creative"] if mode == "approved" else []
        }
        return await next_call(request)
    return TestClient(api)


def test_approved_user_can_access_query_and_settings_without_admin(monkeypatch):
    monkeypatch.setattr(catalog_read, "stats", lambda: {"ok": True, "total": 193794, "last_snapshot_at": ""})
    monkeypatch.setattr(routes.svc, "get_xc_settings_public", lambda: {"ok": True, "schedule_enabled": True})
    c = app()
    assert c.get("/api/tools/xmp-creative/catalog/stats").json()["total"] == 193794
    result = c.get("/api/tools/xmp-creative/settings")
    assert result.status_code == 200
    assert result.json()["can_edit_shared"] is True
    assert c.get("/api/tools/xmp-creative/catalog/stats", headers={"x-role": "denied"}).status_code == 403
    # Administrator account is for approvals; not a substitute for module approval.
    assert c.get("/api/tools/xmp-creative/catalog/stats", headers={"x-role": "admin"}).status_code == 403


def test_catalog_query_is_parameterized_and_avoids_xmp_api(monkeypatch):
    executed = []
    def fake_rows(sql, params=(), *, one=False):
        executed.append((sql, params))
        return {"total": 1} if one else [
            dict(material_key="m", local_id="12345", material_id="a", name="name",
                 designer="designer", tags="tag", folder_id=123,
                 folder_name="dir", video_url="https://example.com/v.mp4",
                 media_ref_kind="remote_url", created_time=datetime(2026, 10, 22),
                 updated_time=None, snapshot_at=datetime(2026, 10, 22))]
    monkeypatch.setattr(catalog_read, "_rows", fake_rows)
    value = catalog_read.list_items(start_date="2026-10-13", end_date="2026-10-22",
                                    folder_id=123, designer="X", tag="Y",
                                    query="' OR 1=1 --")
    assert value["total"] == 1
    assert value["items"][0]["local_id"] == "12345"
    assert all("' OR 1=1 --" not in sql for sql, _ in executed)
    assert any("' OR 1=1 --" in str(p) for _, p in executed)
    assert any("folder_id = %s" in sql for sql, _ in executed)


def test_csv_formula_is_safe():
    assert catalog_routes._safe_csv("=cmd") == "'=cmd"
    assert catalog_routes._safe_csv("+SUM(1)") == "'+SUM(1)"
    assert catalog_routes._safe_csv("ordinary") == "ordinary"


def test_manual_sync_does_not_fall_back_to_a_coworker_local_crawl(monkeypatch):
    monkeypatch.delenv("XMP_CENTRAL_SYNC_BASE_URL", raising=False)
    with pytest.raises(HTTPException) as e:
        central_sync.central_base()
    assert e.value.status_code == 503


def test_review_identity_requires_official_scoped_local_id():
    assert review_registry.keys([identity()], VERSION) == [(SCOPE, "12345", VERSION)]
    with pytest.raises(HTTPException):
        review_registry.keys([{**identity(), "metadata_source": "xmp_page_verified"}], VERSION)
    with pytest.raises(HTTPException):
        review_registry.keys([identity(), identity()], VERSION)


def test_normal_and_abnormal_reports_count_as_completed(tmp_path):
    from openpyxl import Workbook
    first, second = identity("12345"), identity("12346")
    wb = Workbook()
    ws = wb.active
    ws.append(["素材键", "Local ID", "原始文件名", "总体判定",
               "审核状态", "审核版本", "备注/错误"])
    ws.append([first["asset_key"], first["local_id"], "scene.mp4", "正常", "已完成", VERSION, ""])
    ws.append([second["asset_key"], second["local_id"], "scene.mp4", "异常", "已完成", VERSION, ""])
    path = tmp_path / "report.xlsx"
    wb.save(path)
    evidence = review_registry.validate_completed([first, second], [str(path)], VERSION)
    assert evidence[(SCOPE, "12345")][0] == "正常"
    assert evidence[(SCOPE, "12346")][0] == "异常"
    ws["G3"] = "视频模型失败"
    wb.save(path)
    evidence = review_registry.validate_completed([first, second], [str(path)], VERSION)
    assert (SCOPE, "12346") not in evidence


def test_manual_sync_follows_module_approval_and_central_dispatch(monkeypatch):
    from backend.plugins.tools_xmp_creative import central_queue, service
    calls = []
    monkeypatch.setattr(central_queue, "submit", lambda user, data:
                        calls.append((user, data)) or
                        {"ok": True, "central_sync": True, "job_id": "demo", "status": "queued"})
    monkeypatch.setattr(service, "crawl_videos",
                        lambda **_: pytest.fail("colleague must not call XMP directly"))
    c = app()
    body = {"start_date": "2026-10-22", "end_date": "2026-10-22"}
    assert c.post("/api/tools/xmp-creative/crawl", json=body).status_code == 200
    assert len(calls) == 1 and calls[0][0]["id"] == 42
    assert c.post("/api/tools/xmp-creative/crawl", json=body,
                  headers={"x-role": "admin"}).status_code == 403
    assert len(calls) == 1


def test_shared_claim_is_atomic_and_second_client_is_blocked(monkeypatch):
    # This fake connection implements only the statements used by the registry.
    # It never opens a socket or touches company data.
    from copy import deepcopy
    state = {}
    class Cursor:
        def __init__(self, conn):
            self.conn = conn
            self.last = None
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, sql, params=()):
            if "INSERT IGNORE INTO vr_xmp_review_registry" in sql:
                scope, lid, version = params
                state.setdefault((scope,lid,version), dict(state="failed", job_id="",
                                                           lease_expires_at=None))
            elif "SELECT state,lease_expires_at,job_id" in sql:
                self.last = dict(state[params])
            elif "UPDATE vr_xmp_review_registry SET state='pending'" in sql:
                job, owner, scope, lid, version = params
                state[(scope,lid,version)] = dict(state="pending", job_id=job,
                    lease_expires_at=datetime(2099, 1, 1))
            else:
                raise AssertionError("Unexpected SQL " + sql)
        def fetchone(self): return self.last
    class DB:
        def __enter__(self):
            self.before = deepcopy(state)
            return self
        def __exit__(self, exc_type, *_):
            if exc_type is not None:
                state.clear()
                state.update(self.before)
        def cursor(self): return Cursor(self)
    monkeypatch.setattr(review_registry, "db_conn", DB)
    monkeypatch.setattr(review_registry, "enabled", lambda: True)
    review_registry.reserve([identity()], VERSION, "jobA", 11)
    assert state[(SCOPE,"12345",VERSION)]["job_id"] == "jobA"
    with pytest.raises(HTTPException) as conflict:
        review_registry.reserve([identity()], VERSION, "jobB", 22)
    assert conflict.value.status_code == 409
    assert state[(SCOPE,"12345",VERSION)]["job_id"] == "jobA"
    state[(SCOPE,"12345",VERSION)]["state"] = "completed"
    with pytest.raises(HTTPException):
        review_registry.reserve([identity()], VERSION, "jobC", 22)



def test_folder_keyword_filters_actual_materials_not_just_dropdown(monkeypatch):
    queries = []
    def fake_rows(sql, params=(), *, one=False):
        queries.append((sql, params))
        return {"total": 0} if one else []
    monkeypatch.setattr(catalog_read, "_rows", fake_rows)
    result = catalog_read.list_items(start_date="2026-10-24", end_date="2026-10-24",
                                     folder_query="切片", page_size=2)
    assert result["total"] == 0
    assert len(queries) == 2
    assert all("folder_name" in sql and "INSTR(LOWER" in sql for sql, _ in queries)
    assert all("切片" in params for _, params in queries)
    assert all("切片" not in sql for sql, _ in queries)


def test_exact_folder_id_overrides_keyword_filter():
    where, values = catalog_read._where("2026-10-24", "2026-10-24",
                                        111564782, "", "", "", "切片")
    assert "folder_id = %s" in where
    assert "INSTR(LOWER(COALESCE(folder_name" not in where
    assert "切片" not in values
    assert 111564782 in values


def test_catalog_items_and_csv_pass_folder_keyword(monkeypatch):
    calls = []
    def fake_items(**kwargs):
        calls.append(kwargs)
        return {"ok": True, "total": 0, "items": [], "page": 1, "pages": 0,
                "page_size": kwargs.get("page_size", 50)}
    monkeypatch.setattr(catalog_read, "list_items", fake_items)
    monkeypatch.setattr(catalog_read, "iter_export_batches", lambda **kwargs: iter(()))
    c = app()
    items = c.get("/api/tools/xmp-creative/catalog/items",
                  params={"start_date": "2026-10-24", "end_date": "2026-10-24",
                          "folder_query": "切片"})
    assert items.status_code == 200
    exported = c.get("/api/tools/xmp-creative/catalog/export.csv",
                     params={"start_date": "2026-10-24", "end_date": "2026-10-24",
                             "folder_query": "切片"})
    assert exported.status_code == 200
    assert "Local ID" in exported.text
    assert len(calls) == 2
    assert all(x["folder_query"] == "切片" for x in calls)



def test_catalog_resolves_local_id_without_date_or_live_xmp(monkeypatch):
    captured = []
    def fake_rows(sql, params=(), *, one=False):
        captured.append((sql, params))
        return [{
            "local_id": "42338056", "name": "AI剧-切片-29.mp4",
            "video_url": "https://cdn.mobvista.com/video/42338056.mp4",
            "folder_name": "切片", "folder_id": 11122,
            "updated_time": datetime(2026, 10, 26)
        }]
    monkeypatch.setattr(catalog_read, "_rows", fake_rows)
    c = app()
    resp = c.get("/api/tools/xmp-creative/catalog/resolve",
                 params={"local_ids": "42338056"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["items"][0]["original_filename"] == "AI剧-切片-29.mp4"
    assert data["items"][0]["video_url"].startswith("https://")
    assert data["items"][0]["identity_verified"] is False
    assert "created_time >=" not in captured[0][0]
    assert "IN (%s)" in captured[0][0]
    assert captured[0][1] == ("42338056",)
    assert c.get("/api/tools/xmp-creative/catalog/resolve",
                 params={"local_ids": "42338056"},
                 headers={"x-role": "denied"}).status_code == 403


def test_catalog_local_id_ambiguous_records_cannot_be_assigned(monkeypatch):
    monkeypatch.setattr(catalog_read, "_rows", lambda *a, **k: [
        {"local_id": "11", "name": "one", "video_url": "https://cdn.example/1.mp4"},
        {"local_id": "11", "name": "other", "video_url": "https://cdn.example/2.mp4"},
        {"local_id": "12", "name": "unique", "video_url": "https://cdn.example/3.mp4"},
    ])
    result = catalog_read.lookup_by_local_ids(["11", "12", "13"])
    assert result["ambiguous"] == ["11"]
    assert result["not_found"] == ["13"]
    assert [r["local_id"] for r in result["items"]] == ["12"]
    with pytest.raises(HTTPException):
        catalog_read.lookup_by_local_ids(["11 OR 1=1"])
