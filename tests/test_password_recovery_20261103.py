"""Password recovery API permission, token hygiene, and uniform response tests."""
from __future__ import annotations
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.auth import password_recovery, routes, service


def client_with_user(user):
    app = FastAPI()
    @app.middleware("http")
    async def identity(request, call_next):
        request.state.user = user
        return await call_next(request)
    app.include_router(routes.router, prefix="/api/auth")
    return TestClient(app)


def test_password_reset_requires_smtp_config(monkeypatch):
    monkeypatch.delenv("EVA_SMTP_HOST", raising=False)
    monkeypatch.delenv("EVA_SMTP_FROM", raising=False)
    monkeypatch.setattr(service, "ensure_auth_schema", lambda: pytest.fail("should not mutate database"))
    client = client_with_user(None)
    res = client.post("/api/auth/password-reset/request", json={"email": "employee@example.com"})
    assert res.status_code == 503
    assert "SMTP" not in res.text


def test_password_reset_rejects_email_header_injection():
    with pytest.raises(ValueError, match="邮箱"):
        password_recovery._normalize_email("good@example.com\nBcc: victim@example.com")


def test_password_reset_hash_does_not_store_code():
    a = password_recovery._code_hash("staff@example.com", "A1B2C3D4E5F6")
    assert len(a) == 64
    assert "A1B2C3D4E5F6" not in a
    assert a != password_recovery._code_hash("other@example.com", "A1B2C3D4E5F6")


def test_admin_reset_denied_for_normal_user(monkeypatch):
    monkeypatch.setattr(service, "admin_reset_password",
                        lambda *_: pytest.fail("unauthorized reset reached database"))
    res = client_with_user({"id": 2, "permissions": []}).put("/api/auth/users/3/password", json={
        "new_password": "a sensible one time password",
    })
    assert res.status_code == 403


def test_admin_reset_calls_service_without_exposing_new_password(monkeypatch):
    called = []
    monkeypatch.setattr(service, "admin_reset_password",
                        lambda *args: called.append(args))
    res = client_with_user({"id": 1, "permissions": ["eva.account.manage"]}).put(
        "/api/auth/users/3/password", json={"new_password": "a sensible one time password"},
    )
    assert res.status_code == 204
    assert res.text == ""
    assert called == [(1, 3, "a sensible one time password")]


def test_reset_confirm_returns_invalid_code_error(monkeypatch):
    monkeypatch.setattr(password_recovery, "confirm_reset", lambda *args: (_ for _ in ()).throw(ValueError("验证码无效或已过期")))
    res = client_with_user(None).post("/api/auth/password-reset/confirm", json={
        "email": "employee@example.com", "code": "DEADBEEF1234", "new_password": "very long password 123",
    })
    assert res.status_code == 400
    assert "验证码" in res.text


def test_public_user_requires_change_after_admin_reset(monkeypatch):
    monkeypatch.setattr(service, "_roles_and_permissions", lambda cur, uid: (["user"], []))
    result = service.public_user(object(), {
        "id": 13, "username": "test", "display_name": "Test User",
        "email": "test@example.com", "avatar_text": "T", "status": 1,
        "access_level": 2, "password_change_required": 1,
    })
    assert result["password_change_required"] is True
