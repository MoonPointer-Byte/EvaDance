from __future__ import annotations

import os
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.auth import service

router = APIRouter()


class RegisterBody(BaseModel):
    username: str
    password: str
    display_name: str
    email: str


class LoginBody(BaseModel):
    username: str
    password: str
    account_type: Literal["user", "admin"] = "user"


class AccessBody(BaseModel):
    status: int = 1
    access_level: Literal[1, 2] = 2
    permissions: list[str] = Field(default_factory=list)


class PermissionRequestBody(BaseModel):
    permission_code: str
    reason: str = ""


class ReviewBody(BaseModel):
    decision: Literal["approved", "rejected"]


class ProfileBody(BaseModel):
    display_name: str


class PasswordBody(BaseModel):
    current_password: str
    new_password: str


class PasswordResetRequestBody(BaseModel):
    email: str = Field(min_length=3, max_length=255)


class PasswordResetConfirmBody(BaseModel):
    email: str
    code: str
    new_password: str


class AdminPasswordBody(BaseModel):
    new_password: str = Field(min_length=12, max_length=128)


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("/register", status_code=201)
def register(body: RegisterBody):
    try:
        return {"user": service.register_user(body.username, body.password, body.display_name, body.email)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    user = service.authenticate(
        body.username,
        body.password,
        body.account_type,
        allow_local_dev=service.local_dev_request_allowed(
            _client_ip(request),
            request.headers.get("origin"),
        ),
    )
    if not user:
        raise HTTPException(401, "账号或密码错误，或账号暂不可用")
    token = service.create_session(user["id"], request.headers.get("user-agent"), _client_ip(request))
    response.set_cookie(
        service.SESSION_COOKIE, token, httponly=True,
        secure=os.getenv("EVA_COOKIE_SECURE", "0") == "1", samesite="lax",
        max_age=max(1, min(int(os.getenv("EVA_SESSION_HOURS", "12")), 168)) * 3600,
        path="/",
    )
    return {"user": user}


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response):
    service.revoke_session(request.cookies.get(service.SESSION_COOKIE))
    response.delete_cookie(service.SESSION_COOKIE, path="/")


@router.get("/me")
def me(request: Request):
    return {"user": request.state.user}


@router.put("/me/profile")
def update_profile(body: ProfileBody, request: Request):
    try:
        return {"user": service.update_profile(request.state.user["id"], body.display_name)}
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/me/password", status_code=204)
def change_password(body: PasswordBody, request: Request, response: Response):
    try:
        service.change_password(request.state.user["id"], body.current_password, body.new_password)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    response.delete_cookie(service.SESSION_COOKIE, path="/")


@router.post("/password-reset/request")
def password_reset_request(body: PasswordResetRequestBody, request: Request):
    from backend.auth.password_recovery import request_reset
    try:
        return {"message": request_reset(body.email, _client_ip(request))}
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/password-reset/confirm")
def password_reset_confirm(body: PasswordResetConfirmBody):
    from backend.auth.password_recovery import confirm_reset
    try:
        confirm_reset(body.email, body.code, body.new_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"message": "密码已更新，请使用新密码登录"}


@router.put("/users/{user_id}/password", status_code=204)
def admin_reset_user_password(user_id: int, body: AdminPasswordBody, request: Request):
    if "eva.account.manage" not in request.state.user["permissions"]:
        raise HTTPException(403, "仅管理员可重置用户密码")
    try:
        service.admin_reset_password(request.state.user["id"], user_id, body.new_password)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/permissions")
def permissions(request: Request):
    return {"items": service.permission_catalog()}


@router.get("/users")
def users(request: Request):
    if "eva.account.manage" not in request.state.user["permissions"]:
        raise HTTPException(403, "仅管理员可管理用户")
    return {"items": service.list_users()}


@router.put("/users/{user_id}/access")
def update_access(user_id: int, body: AccessBody, request: Request):
    if "eva.account.manage" not in request.state.user["permissions"]:
        raise HTTPException(403, "仅管理员可管理用户")
    try:
        return {"user": service.set_user_access(request.state.user["id"], user_id, body.status, body.permissions, body.access_level)}
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/permission-requests")
def permission_requests(request: Request):
    return {"items": service.list_permission_requests(request.state.user)}


@router.post("/permission-requests", status_code=201)
def request_permission(body: PermissionRequestBody, request: Request):
    try:
        return {"request": service.create_permission_request(request.state.user, body.permission_code, body.reason)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/permission-requests/{request_id}/review")
def review_permission(request_id: int, body: ReviewBody, request: Request):
    if "eva.account.manage" not in request.state.user["permissions"]:
        raise HTTPException(403, "仅管理员可审批权限申请")
    try:
        return {"request": service.review_permission_request(request.state.user["id"], request_id, body.decision)}
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
