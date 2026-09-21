from __future__ import annotations

from contextlib import contextmanager

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import service
from backend.auth.middleware import AuthenticationMiddleware
from backend.plugins.drama_platform import pages
from backend.plugins.drama_platform.identity import _canonical_identity_username


def _guarded_client(monkeypatch, permissions: list[str], *, is_admin: bool = False) -> TestClient:
    monkeypatch.setattr(service, "user_from_token", lambda _token: {
        "id": 1,
        "username": "test-user",
        "is_admin": is_admin,
        "permissions": permissions,
    })
    app = FastAPI()
    app.add_middleware(AuthenticationMiddleware)

    @app.get("/api/drama/projects")
    def projects():
        return {"ok": True}

    @app.put("/api/drama/workbench/rule-libraries/rule_1")
    def rules():
        return {"ok": True}

    @app.post("/api/drama/users")
    def users():
        return {"ok": True}

    return TestClient(app)


def test_scenario_a_eva_admin_has_no_implicit_drama_access(monkeypatch):
    client = _guarded_client(monkeypatch, ["eva.account.manage"], is_admin=True)
    assert client.get("/api/drama/projects").status_code == 403
    assert client.put("/api/drama/workbench/rule-libraries/rule_1").status_code == 403


def test_scenario_b_drama_admin_has_drama_management_without_eva_admin(monkeypatch):
    capabilities = ["drama.access", "drama.rule.manage", "drama.user.manage"]
    client = _guarded_client(monkeypatch, capabilities)
    assert client.get("/api/drama/projects").status_code == 200
    assert client.put("/api/drama/workbench/rule-libraries/rule_1").status_code == 200
    assert client.post("/api/drama/users").status_code == 200
    assert "eva.account.manage" not in capabilities


def test_scenario_c_drama_user_cannot_manage_rules_or_users(monkeypatch):
    client = _guarded_client(monkeypatch, ["drama.access"])
    assert client.get("/api/drama/projects").status_code == 200
    assert client.put("/api/drama/workbench/rule-libraries/rule_1").status_code == 403
    assert client.post("/api/drama/users").status_code == 403


def test_scenario_d_dual_admin_keeps_both_capability_sets(monkeypatch):
    capabilities = ["eva.account.manage", "drama.access", "drama.rule.manage", "drama.user.manage"]
    client = _guarded_client(monkeypatch, capabilities, is_admin=True)
    assert client.get("/api/drama/projects").status_code == 200
    assert client.put("/api/drama/workbench/rule-libraries/rule_1").status_code == 200


def test_scenario_e_unauthorized_user_is_rejected_from_api(monkeypatch):
    client = _guarded_client(monkeypatch, [])
    assert client.get("/api/drama/projects").status_code == 403


def test_direct_drama_management_page_requires_rule_capability(monkeypatch):
    monkeypatch.setattr(service, "user_from_token", lambda _token: {
        "id": 2, "permissions": ["drama.access"], "is_admin": False,
    })
    app = FastAPI()
    app.include_router(pages.router)
    assert TestClient(app).get("/ui/rules-admin").status_code == 403


def test_permission_prefixes_choose_the_narrow_management_capability():
    assert service.required_permission("/api/drama/projects") == "drama.access"
    assert service.required_permission("/api/drama/users") == "drama.user.manage"
    assert service.required_permission("/api/drama/workbench/rule-libraries") == "drama.rule.manage"


def test_role_capability_projection_separates_eva_and_drama(monkeypatch):
    row = {
        "id": 8, "username": "role-test", "display_name": "角色测试", "email": "r@example.com",
        "avatar_text": "角", "status": 1, "access_level": 2,
    }
    monkeypatch.setattr(service, "_roles_and_permissions", lambda _cur, _id: (
        ["admin"], ["eva.account.manage", "tools.bi-scraper"],
    ))
    eva_admin = service.public_user(object(), row)
    assert eva_admin["is_admin"] is True
    assert not any(code.startswith("drama.") for code in eva_admin["permissions"])

    monkeypatch.setattr(service, "_roles_and_permissions", lambda _cur, _id: (
        ["drama_admin"], ["drama.access", "drama.rule.manage", "drama.user.manage"],
    ))
    drama_admin = service.public_user(object(), row)
    assert drama_admin["is_admin"] is False
    assert "eva.account.manage" not in drama_admin["permissions"]


def test_legacy_identity_uses_a_stable_namespace_instead_of_raw_username():
    first, first_suffix = _canonical_identity_username("Admin")
    second, second_suffix = _canonical_identity_username("Admin")
    assert first == second
    assert first.startswith("drama__admin_")
    assert first_suffix == second_suffix
    assert first != "admin"
    assert len(first) <= 64


def test_unified_login_preserves_legacy_username_case(monkeypatch):
    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def execute(self, *_args):
            return None

        def fetchone(self):
            return None

    class Connection:
        def cursor(self):
            return Cursor()

    @contextmanager
    def fake_connection():
        yield Connection()

    submitted: list[str] = []

    def fake_legacy_login(_cur, username: str, _password: str):
        submitted.append(username)
        return {"id": 99, "is_admin": False, "permissions": ["drama.access"]}

    monkeypatch.setattr(service, "ensure_auth_schema", lambda: None)
    monkeypatch.setattr(service, "db_conn", fake_connection)
    monkeypatch.setattr(
        "backend.plugins.drama_platform.identity.authenticate_legacy_and_link",
        fake_legacy_login,
    )

    assert service.authenticate("  LW  ", "123456", expected_role="user")["id"] == 99
    assert submitted == ["LW"]
