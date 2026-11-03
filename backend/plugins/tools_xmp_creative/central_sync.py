"""Dispatch manual XMP refresh to the centrally maintained host.

Never silently start independent client crawlers. Central host configuration is
explicit, and the existing approved-user EVA session is forwarded only to the
administrator-configured fixed central endpoint. No secrets in browser payload.
"""
from __future__ import annotations

import os
from urllib.parse import urlparse

from fastapi import HTTPException, Request


def central_base() -> str:
    raw = os.getenv("XMP_CENTRAL_SYNC_BASE_URL", "").strip().rstrip("/")
    if not raw:
        raise HTTPException(503, "尚未配置 Mac mini 中央同步地址；不会在此电脑单独抓取")
    u = urlparse(raw)
    if u.username or u.password or u.query or u.fragment or u.path not in ("", "/"):
        raise HTTPException(503, "中央同步服务配置无效")
    host = u.hostname or ""
    if u.scheme != "https":
        # Session cookies may include a logged-in colleague's identity.
        # Private LAN addresses are not a substitute for verified TLS.
        raise HTTPException(503, "中央同步必须使用可验证 HTTPS，禁止明文转发登录会话")
    if not host:
        raise HTTPException(503, "中央同步地址没有主机名")
    return raw


def dispatch(request: Request, data: dict) -> dict:
    from backend.auth.service import SESSION_COOKIE
    from backend.integrations.direct_session import direct_session
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "请先使用已授权账号登录 EVA")
    if request.headers.get("x-eva-xmp-sync-hop"):
        raise HTTPException(503, "中央同步代理形成循环")
    base = central_base()
    ca = os.getenv("XMP_BROKER_CA_FILE", "").strip()
    if ca and not os.path.isfile(ca):
        raise HTTPException(503, "同步服务 CA 证书文件不存在")
    try:
        res = direct_session().post(
            base + "/api/tools/xmp-creative/crawl",
            json=data, cookies={SESSION_COOKIE: token},
            headers={"X-EVA-XMP-Sync-Hop": "1"},
            timeout=(5, 20), allow_redirects=False, verify=ca or True,
        )
    except Exception as exc:
        raise HTTPException(503, "中央同步服务不可用；尚未提交新的同步任务") from exc
    if res.status_code in (401, 403):
        raise HTTPException(res.status_code, "中央同步服务拒绝当前账号，请检查授权与登录状态")
    if res.status_code != 200:
        raise HTTPException(503, "中央同步服务未确认接收任务")
    try:
        result = res.json()
    except ValueError as exc:
        raise HTTPException(503, "中央同步服务返回格式不正确") from exc
    if not isinstance(result, dict) or not result.get("job_id"):
        raise HTTPException(503, "中央同步服务未返回有效任务编号")
    return {**result, "central_sync": True}
