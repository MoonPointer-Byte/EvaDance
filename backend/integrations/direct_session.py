"""直连 HTTP Session：忽略 Cursor/Clash 注入的系统代理。"""

from __future__ import annotations

import os

import requests


def _use_system_proxy() -> bool:
    return str(os.getenv("EVA_USE_SYSTEM_PROXY") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def direct_session() -> requests.Session:
    """公司内网 BI / 飞书走直连。本地 55112 一类代理常对 CONNECT 返回 403。"""
    session = requests.Session()
    if not _use_system_proxy():
        session.trust_env = False
        session.proxies = {"http": None, "https": None}
    return session
