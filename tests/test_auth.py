from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import routes, service
from backend.auth.middleware import AuthenticationMiddleware


@pytest.mark.parametrize("password", ["short", "password123!", "123456789"])
def test_rejects_weak_or_common_passwords(password: str):
    with pytest.raises(ValueError):
        service.validate_password(password)


def test_accepts_long_passphrase():
    service.validate_password("correct horse battery staple")


def test_rejects_empty_display_name():
    with pytest.raises(ValueError, match="显示名"):
        service.validate_display_name("   ")


def test_authenticated_user_can_update_own_profile(monkeypatch):
    monkeypatch.setattr(service, "update_profile", lambda user_id, name: {
        "id": user_id, "display_name": name,
    })
    app = FastAPI()
    @app.middleware("http")
    async def attach_user(request, call_next):
        request.state.user = {"id": 3, "is_admin": False, "permissions": []}
        return await call_next(request)
    app.include_router(routes.router, prefix="/api/auth")
    response = TestClient(app).put("/api/auth/me/profile", json={"display_name": "新显示名"})
    assert response.status_code == 200
    assert response.json()["user"]["display_name"] == "新显示名"


def test_password_change_revokes_login_cookie(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "change_password", lambda user_id, current, new: calls.append((user_id, current, new)))
    app = FastAPI()
    @app.middleware("http")
    async def attach_user(request, call_next):
        request.state.user = {"id": 3, "is_admin": False, "permissions": []}
        return await call_next(request)
    app.include_router(routes.router, prefix="/api/auth")
    response = TestClient(app).put("/api/auth/me/password", json={
        "current_password": "old secure password", "new_password": "new secure password",
    })
    assert response.status_code == 204
    assert calls == [(3, "old secure password", "new secure password")]
    assert service.SESSION_COOKIE in response.headers.get("set-cookie", "")


def test_registration_never_accepts_admin_role(monkeypatch):
    captured = {}
    def fake_register(username, password, display_name, email):
        captured.update(username=username, password=password, display_name=display_name, email=email)
        return {"id": 7}
    monkeypatch.setattr(service, "register_user", fake_register)
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/auth")
    client = TestClient(app)
    response = client.post("/api/auth/register", json={
        "username": "normal.user", "password": "a secure passphrase", "display_name": "普通用户",
        "email": "user@example.com", "role": "admin",
    })
    assert response.status_code == 201
    assert "role" not in captured


def test_admin_login_requests_admin_identity(monkeypatch):
    calls = []
    monkeypatch.setattr(
        service,
        "authenticate",
        lambda u, p, role, **kwargs: calls.append((role, kwargs.get("allow_local_dev"))) or None,
    )
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/auth")
    response = TestClient(app).post("/api/auth/login", json={
        "username": "admin", "password": "not-the-real-password", "account_type": "admin",
    })
    assert response.status_code == 401
    assert calls == [("admin", False)]


def test_local_dev_login_and_session_do_not_use_mysql(monkeypatch):
    monkeypatch.setenv("EVA_ENV", "development")
    monkeypatch.setenv("EVA_LOCAL_DEV_AUTH", "1")
    monkeypatch.setenv("EVA_LOCAL_DEV_USERNAME", "localdev")
    monkeypatch.setenv("EVA_LOCAL_DEV_PASSWORD", "a-local-development-passphrase")
    monkeypatch.setenv("EVA_LOCAL_DEV_DISPLAY_NAME", "本地开发者")
    monkeypatch.setattr(
        service,
        "db_conn",
        lambda: pytest.fail("local development authentication must not access MySQL"),
    )

    user = service.authenticate(
        "localdev",
        "a-local-development-passphrase",
        "user",
        allow_local_dev=True,
    )
    assert user is not None
    assert user["auth_source"] == "local_dev"
    assert user["is_admin"] is False
    assert set(user["permissions"]) == service.USER_ASSIGNABLE_PERMISSIONS
    assert "eva.account.manage" not in user["permissions"]

    token = service.create_session(user["id"], "pytest", "127.0.0.1")
    assert service.user_from_token(token)["username"] == "localdev"
    service.revoke_session(token)
    assert service.user_from_token(token) is None


def test_local_dev_admin_login_has_only_control_plane_permissions(monkeypatch):
    monkeypatch.setenv("EVA_ENV", "development")
    monkeypatch.setenv("EVA_LOCAL_DEV_AUTH", "1")
    monkeypatch.setenv("EVA_LOCAL_DEV_ADMIN_USERNAME", "localadmin")
    monkeypatch.setenv("EVA_LOCAL_DEV_ADMIN_PASSWORD", "a-local-admin-passphrase")
    monkeypatch.setenv("EVA_LOCAL_DEV_ADMIN_DISPLAY_NAME", "本地测试管理员")
    monkeypatch.setattr(
        service,
        "db_conn",
        lambda: pytest.fail("local development administrator must not access MySQL during login"),
    )

    user = service.authenticate(
        "localadmin",
        "a-local-admin-passphrase",
        "admin",
        allow_local_dev=True,
    )
    assert user is not None
    assert user["auth_source"] == "local_dev"
    assert user["is_admin"] is True
    assert set(user["permissions"]) == service.ADMIN_PERMISSIONS
    assert "drama.access" not in user["permissions"]

    token = service.create_session(user["id"], "pytest", "127.0.0.1")
    session_user = service.user_from_token(token)
    assert session_user["username"] == "localadmin"
    assert session_user["is_admin"] is True
    service.revoke_session(token)


def test_local_dev_admin_cannot_use_user_login_tab(monkeypatch):
    monkeypatch.setenv("EVA_ENV", "development")
    monkeypatch.setenv("EVA_LOCAL_DEV_AUTH", "1")
    monkeypatch.setenv("EVA_LOCAL_DEV_ADMIN_USERNAME", "localadmin")
    monkeypatch.setenv("EVA_LOCAL_DEV_ADMIN_PASSWORD", "a-local-admin-passphrase")
    monkeypatch.setattr(
        service,
        "db_conn",
        lambda: pytest.fail("local admin role mismatch must not fall through to MySQL"),
    )

    assert service.authenticate(
        "localadmin",
        "a-local-admin-passphrase",
        "user",
        allow_local_dev=True,
    ) is None


def test_local_dev_login_wrong_password_does_not_fall_through_to_mysql(monkeypatch):
    monkeypatch.setenv("EVA_ENV", "development")
    monkeypatch.setenv("EVA_LOCAL_DEV_AUTH", "1")
    monkeypatch.setenv("EVA_LOCAL_DEV_USERNAME", "localdev")
    monkeypatch.setenv("EVA_LOCAL_DEV_PASSWORD", "a-local-development-passphrase")
    monkeypatch.setattr(
        service,
        "db_conn",
        lambda: pytest.fail("wrong local password must not fall through to MySQL"),
    )

    assert service.authenticate(
        "localdev",
        "wrong-password",
        "user",
        allow_local_dev=True,
    ) is None


def test_local_dev_auth_is_disabled_in_production(monkeypatch):
    monkeypatch.setenv("EVA_ENV", "production")
    monkeypatch.setenv("EVA_LOCAL_DEV_AUTH", "1")
    monkeypatch.setenv("EVA_LOCAL_DEV_USERNAME", "localdev")
    monkeypatch.setenv("EVA_LOCAL_DEV_PASSWORD", "a-local-development-passphrase")

    assert service.local_dev_user() is None


@pytest.mark.parametrize(
    ("client_host", "origin", "allowed"),
    [
        ("127.0.0.1", "http://127.0.0.1:5173", True),
        ("::1", "http://localhost:5173", True),
        ("127.0.0.1", "http://172.17.34.85:5173", False),
        ("172.17.34.85", "http://172.17.34.85:5173", False),
    ],
)
def test_local_dev_request_is_loopback_only(client_host, origin, allowed):
    assert service.local_dev_request_allowed(client_host, origin) is allowed


def test_user_login_rejects_an_eva_admin_identity(monkeypatch):
    class FakeHash:
        @staticmethod
        def verify(_password, _stored):
            return True
    class Cursor:
        def __init__(self): self.last_sql = ""
        def execute(self, sql, _params=()): self.last_sql = sql
        def fetchone(self):
            if "auth_login_state" in self.last_sql: return None
            if "FROM users" in self.last_sql: return {"id": 1, "username": "admin", "display_name": "管理", "email": "a@b.co", "avatar_text": "管", "status": 1, "password_hash": "hash"}
            return None
        def fetchall(self): return []
        def __enter__(self): return self
        def __exit__(self, *_args): pass
    class Conn:
        def cursor(self): return Cursor()
    class Context:
        def __enter__(self): return Conn()
        def __exit__(self, *_args): pass
    monkeypatch.setattr(service, "ensure_auth_schema", lambda: None)
    monkeypatch.setattr(service, "PASSWORD_HASH", FakeHash())
    monkeypatch.setattr(service, "db_conn", lambda: Context())
    monkeypatch.setattr(service, "public_user", lambda _cur, row: {
        "id": row["id"], "is_admin": True, "permissions": ["eva.account.manage"]
    })
    assert service.authenticate("admin", "valid-password", "user") is None
    assert service.authenticate("admin", "valid-password", "admin")["is_admin"] is True


def test_unauthenticated_api_is_rejected(monkeypatch):
    monkeypatch.setattr(service, "user_from_token", lambda _token: None)
    app = FastAPI()
    app.add_middleware(AuthenticationMiddleware)
    @app.get("/api/private")
    def private():
        return {"secret": True}
    response = TestClient(app).get("/api/private")
    assert response.status_code == 401


def test_permission_is_checked_server_side(monkeypatch):
    monkeypatch.setattr(service, "user_from_token", lambda _token: {
        "id": 1, "is_admin": False, "permissions": [],
    })
    monkeypatch.setattr(service, "required_permission", lambda _path: "tools.bi-scraper")
    app = FastAPI()
    app.add_middleware(AuthenticationMiddleware)
    @app.get("/api/tools/bi/private")
    def private():
        return {"secret": True}
    response = TestClient(app).get("/api/tools/bi/private")
    assert response.status_code == 403


def test_admin_role_does_not_bypass_missing_capability(monkeypatch):
    monkeypatch.setattr(service, "user_from_token", lambda _token: {
        "id": 1, "is_admin": True, "permissions": [],
    })
    monkeypatch.setattr(service, "required_permission", lambda _path: "tools.bi-scraper")
    app = FastAPI()
    app.add_middleware(AuthenticationMiddleware)
    @app.get("/api/tools/bi/private")
    def private():
        return {"ok": True}
    response = TestClient(app).get("/api/tools/bi/private")
    assert response.status_code == 403


def test_regular_user_can_submit_permission_request(monkeypatch):
    monkeypatch.setattr(service, "create_permission_request", lambda user, code, reason: {
        "id": 9, "permission_code": code, "reason": reason, "status": "pending",
    })
    app = FastAPI()
    @app.middleware("http")
    async def attach_user(request, call_next):
        request.state.user = {"id": 3, "is_admin": False, "permissions": []}
        return await call_next(request)
    app.include_router(routes.router, prefix="/api/auth")
    response = TestClient(app).post("/api/auth/permission-requests", json={
        "permission_code": "tools.bi-scraper", "reason": "需要查询投放数据",
    })
    assert response.status_code == 201
    assert response.json()["request"]["status"] == "pending"


def test_regular_user_cannot_review_permission_request(monkeypatch):
    app = FastAPI()
    @app.middleware("http")
    async def attach_user(request, call_next):
        request.state.user = {"id": 3, "is_admin": False, "permissions": []}
        return await call_next(request)
    app.include_router(routes.router, prefix="/api/auth")
    response = TestClient(app).post("/api/auth/permission-requests/9/review", json={"decision": "approved"})
    assert response.status_code == 403


def test_level_one_user_receives_all_business_permissions(monkeypatch):
    monkeypatch.setattr(service, "_roles_and_permissions", lambda _cur, _user_id: (["user"], []))
    row = {
        "id": 8, "username": "level-one", "display_name": "一级用户", "email": "one@example.com",
        "avatar_text": "一", "status": 1, "access_level": 1,
    }
    user = service.public_user(object(), row)
    assert user["access_level"] == 1
    assert set(user["permissions"]) == service.USER_ASSIGNABLE_PERMISSIONS
    assert "drama.access" in user["permissions"]
    assert "drama.rule.manage" not in user["permissions"]


def test_permission_catalog_exposes_five_user_business_categories_only():
    catalog = service.permission_catalog()
    assert {item["category"] for item in catalog} == {"tools", "automation", "drama", "agent", "resources"}
    assert "drama.access" in {item["code"] for item in catalog}
    assert not ({"eva.account.manage", "drama.rule.manage", "drama.user.manage"} & {item["code"] for item in catalog})
