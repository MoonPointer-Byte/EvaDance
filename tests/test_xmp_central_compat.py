"""RC4 staging-only tests. Never start a real synchronization task."""
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from backend.plugins.tools_xmp_creative import routes, catalog, catalog_routes

def _app():
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/tools/xmp-creative")
    @app.middleware("http")
    async def identity(request: Request, call_next):
        role = request.headers.get("x-role", "user")
        request.state.user = ({"id": None, "permissions": [], "is_admin": False} if role == "guest" else
            {"id": 1, "permissions": ([] if role == "denied" else ["tools.xmp-creative"]), "is_admin": role == "admin"})
        return await call_next(request)
    return app

def test_catalog_access(monkeypatch):
    monkeypatch.setattr(catalog, "stats", lambda: {"ok": True, "total": 193794})
    client = TestClient(_app())
    url = "/api/tools/xmp-creative/catalog/stats"
    assert client.get(url).json()["total"] == 193794
    assert client.get(url, headers={"x-role": "admin"}).status_code == 200
    assert client.get(url, headers={"x-role": "denied"}).status_code == 403
    assert client.get(url, headers={"x-role": "guest"}).status_code == 401

def test_admin_apis_stay_protected():
    client = TestClient(_app())
    base = "/api/tools/xmp-creative"
    for path in ["/meta", "/settings", "/folders", "/jobs"]:
        assert client.get(base + path).status_code == 403, path
    for path in ["/folders/search", "/crawl", "/settings/test"]:
        assert client.post(base + path, json={}).status_code == 403, path
    assert client.patch(base + "/settings", json={}).status_code == 403
    assert client.get(base + "/jobs/some-id").status_code == 403

def test_admin_meta_works_without_sync(monkeypatch):
    monkeypatch.setattr(routes.svc, "list_jobs", lambda limit: [])
    monkeypatch.setattr(routes.svc, "get_xc_settings_public", lambda: {"ok": True, "schedule_enabled": True})
    c = TestClient(_app())
    assert c.get("/api/tools/xmp-creative/meta", headers={"x-role":"admin"}).json()["schedule_enabled"]

def test_query_is_parameterized(monkeypatch):
    calls = []
    def fake(sql, params=(), *, one=False):
        calls.append((sql,params))
        return {"total":0} if one else []
    monkeypatch.setattr(catalog,"_query",fake)
    catalog.list_materials(start_date="2026-10-13",end_date="2026-10-21",folder_id=111564782,query="' OR 1=1--")
    assert "folder_id = %s" in calls[0][0]
    assert "OR 1=1--" not in calls[0][0]

def test_csv_sanitized():
    assert catalog_routes._safe_csv_value("=HYPERLINK(1)") == "'=HYPERLINK(1)"
