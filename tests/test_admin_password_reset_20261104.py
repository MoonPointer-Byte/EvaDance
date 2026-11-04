"""On-demand admin-only password reset, without public recovery or SMTP."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from backend.auth import routes, service


def client_with_user(user):
    app = FastAPI()

    @app.middleware("http")
    async def identity(request, call_next):
        request.state.user = user
        return await call_next(request)

    app.include_router(routes.router, prefix="/api/auth")
    return TestClient(app)


def test_public_password_recovery_api_is_not_registered():
    client = client_with_user(None)
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/auth/password-reset/request" not in paths
    assert "/api/auth/password-reset/confirm" not in paths
    assert client.post("/api/auth/password-reset/request", json={"email": "test@example.invalid"}).status_code == 404
    assert client.post("/api/auth/password-reset/confirm", json={
        "email": "test@example.invalid", "code": "000000", "new_password": "any passphrase",
    }).status_code == 404


def test_admin_reset_denied_for_normal_user(monkeypatch):
    monkeypatch.setattr(service, "admin_reset_password",
                        lambda *_: pytest.fail("unauthorized reset reached database"))
    res = client_with_user({"id": 2, "permissions": []}).put(
        "/api/auth/users/3/password", json={"new_password": "a sensible one time password"})
    assert res.status_code == 403


def test_admin_reset_is_explicit_and_scoped_to_selected_user(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "admin_reset_password",
                        lambda actor_id, target_id, pwd: calls.append((actor_id, target_id, pwd)))
    client = client_with_user({"id": 1, "permissions": ["eva.account.manage"]})
    assert not calls
    res = client.put("/api/auth/users/3/password", json={
        "new_password": "a sensible one time password",
    })
    assert res.status_code == 204
    assert res.text == ""
    assert calls == [(1, 3, "a sensible one time password")]


@pytest.mark.parametrize("password", ["too-short", "12345678901"])
def test_admin_reset_rejects_short_password_before_service_call(monkeypatch, password):
    monkeypatch.setattr(service, "admin_reset_password",
                        lambda *_: pytest.fail("password rejected before service call"))
    res = client_with_user({"id": 1, "permissions": ["eva.account.manage"]}).put(
        "/api/auth/users/3/password", json={"new_password": password})
    assert res.status_code == 422


def test_public_user_requires_change_after_admin_reset(monkeypatch):
    monkeypatch.setattr(service, "_roles_and_permissions", lambda _cur, _uid: (["user"], []))
    user = service.public_user(object(), {
        "id": 13, "username": "synthetic-test-member", "display_name": "Test User",
        "email": "synthetic@example.invalid", "avatar_text": "T", "status": 1,
        "access_level": 2, "password_change_required": 1,
    })
    assert user["password_change_required"] is True
