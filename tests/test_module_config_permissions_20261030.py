"""Regression: only approved business users edit their own module configuration.

The test uses injected identities and mocked settings; no real MySQL or paid API call.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend.auth import service as auth_service
from backend.plugins.tools_video_review import routes as vr_routes
from backend.plugins.tools_xmp_creative import routes as xmp_routes
from backend.services.module_settings import can_manage_shared_config


def make_client(module, monkeypatch):
    app = FastAPI()
    if module == "video":
        # Router lifespan includes production jobs/DB init; this permission test
        # must never connect to a real MySQL or modify actual review workspaces.
        for startup_name in (
            "ensure_vr_settings", "ensure_project_dirs",
            "reap_stale_running_jobs", "prune_video_review_workspace",
            "purge_loadtest_jobs",
        ):
            monkeypatch.setattr(vr_routes.svc, startup_name, lambda *args, **kwargs: None)
        monkeypatch.setattr(vr_routes.svc, "get_vr_settings_public", lambda: {"api_key_masked": "********"})
        monkeypatch.setattr(vr_routes.svc, "update_vr_settings", lambda **kw: {"updated": True})
        monkeypatch.setattr(vr_routes.svc, "list_provider_models", lambda **kw: {"models": []})
        app.include_router(vr_routes.router, prefix="/api/tools/video-review")
        base = "/api/tools/video-review/settings"
        permission = "tools.video-review"
    else:
        # Skip XMP router startup in the isolated settings/permissions harness;
        # real XMP startup scheduling and DB mutations are exercised elsewhere.
        monkeypatch.setenv("EVA_XMP_DEV_READ_ONLY", "1")
        monkeypatch.setattr(xmp_routes.svc, "get_xc_settings_public", lambda: {"ok": True})
        monkeypatch.setattr(xmp_routes.svc, "update_xc_settings", lambda **kw: {"updated": True})
        app.include_router(xmp_routes.router, prefix="/api/tools/xmp-creative")
        base = "/api/tools/xmp-creative/settings"
        permission = "tools.xmp-creative"

    @app.middleware("http")
    async def attach(request: Request, call_next):
        role = request.headers.get("x-test-role", "approved")
        user = {
            "approved": {"id": 27, "permissions": [permission], "is_admin": False},
            "admin": {"id": 1, "permissions": ["eva.account.manage"], "is_admin": True},
            "unapproved": {"id": 28, "permissions": [], "is_admin": False},
            "guest": {"id": None, "permissions": [permission], "is_admin": False},
        }[role]
        request.state.user = user
        return await call_next(request)
    return TestClient(app), base


def test_video_settings_approved_user_can_read_edit_and_list_models(monkeypatch):
    c, path = make_client("video", monkeypatch)
    with c:
        response = c.get(path)
        assert response.status_code == 200 and response.json()["can_edit_shared"] is True
        assert c.patch(path, json={}).status_code == 200
        assert c.post(path + "/models", json={}).status_code == 200


def test_video_settings_admin_guest_and_unapproved_cannot_write(monkeypatch):
    c, path = make_client("video", monkeypatch)
    with c:
        for role in ("admin", "unapproved", "guest"):
            headers = {"x-test-role": role}
            assert c.get(path, headers=headers).json()["can_edit_shared"] is False
            assert c.patch(path, json={}, headers=headers).status_code == 403
            assert c.post(path + "/models", json={}, headers=headers).status_code == 403


def test_xmp_settings_approved_user_can_edit_admin_cannot(monkeypatch):
    c, path = make_client("xmp", monkeypatch)
    with c:
        assert c.get(path).json()["can_edit_shared"] is True
        assert c.patch(path, json={}).status_code == 200
        for role in ("admin", "unapproved", "guest"):
            assert c.get(path, headers={"x-test-role": role}).status_code in (401, 403)


def test_module_setting_permissions_do_not_expose_admin_or_other_module():
    assert can_manage_shared_config({"id": 7, "permissions": ["tools.video-review"]}, module="video-review")
    assert not can_manage_shared_config({"id": 7, "permissions": ["tools.video-review"]}, module="xmp-creative")
    assert not can_manage_shared_config({"id": 7, "permissions": ["eva.account.manage"]}, module="video-review")
    assert not can_manage_shared_config({"id": None, "permissions": ["tools.video-review"]}, module="video-review")


def test_drama_rules_follow_drama_module_permission():
    assert auth_service.required_permission("/api/drama/ui/rules-admin") == "drama.access"
    assert auth_service.required_permission("/api/drama/workbench/rule-libraries") == "drama.access"
    assert auth_service.ADMIN_PERMISSIONS == {"eva.account.manage"}


def test_no_business_links_left_in_admin_navigation_or_profile():
    root = Path(__file__).resolve().parents[1]
    admin_nav = (root / "frontend/src/components/AppLayout.tsx").read_text()
    admin_segment = admin_nav.split("const ADMIN_LINKS:", 1)[1].split("];", 1)[0]
    assert "/drama/rules" not in admin_segment
    profile = (root / "frontend/src/pages/ProfilePage.tsx").read_text()
    assert "公司共享 API 配置" not in profile
    app = (root / "frontend/src/App.tsx").read_text()
    admin_routes = app.split("if (user.is_admin)", 1)[1].split("return (", 2)[1].split("return (", 1)[0]
    assert 'tools/xmp-creative/settings' not in admin_routes
    assert 'tools/video-review/settings' not in admin_routes
    assert 'drama/rules' not in admin_routes
