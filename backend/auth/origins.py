"""可信前端 Origin：本机 + 局域网私网，便于同网段访问上传等写操作。"""

from __future__ import annotations

import os
import re
from urllib.parse import urlparse

# 本机常见开发前端
_DEFAULT_ORIGINS = frozenset(
    {
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    }
)

# localhost / 127.0.0.1 / 10.* / 192.168.* / 172.16–31.*
_PRIVATE_HOST_RE = re.compile(
    r"^(?:"
    r"localhost|127\.0\.0\.1|"
    r"10(?:\.\d{1,3}){3}|"
    r"192\.168(?:\.\d{1,3}){2}|"
    r"172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2}"
    r")$"
)

# 供 CORSMiddleware.allow_origin_regex 使用
LAN_ORIGIN_REGEX = (
    r"https?://("
    r"localhost|127\.0\.0\.1|"
    r"10(?:\.\d{1,3}){3}|"
    r"192\.168(?:\.\d{1,3}){2}|"
    r"172\.(?:1[6-9]|2\d|3[0-1])(?:\.\d{1,3}){2}"
    r")(:\d+)?"
)

# 含浏览器扩展 Origin（悬浮插件面板）
CORS_ORIGIN_REGEX = rf"(?:{LAN_ORIGIN_REGEX})|(?:chrome-extension://[a-z0-9-]+)"


def configured_origins() -> set[str]:
    raw = os.getenv("EVA_ALLOWED_ORIGINS", "")
    extra = {item.strip() for item in raw.split(",") if item.strip()}
    return set(_DEFAULT_ORIGINS) | extra


def is_allowed_origin(origin: str | None) -> bool:
    """无 Origin（部分同站请求）视为通过；显式列表或私网 IP 主机名通过。"""
    if not origin:
        return True
    if origin in configured_origins():
        return True
    try:
        parsed = urlparse(origin)
    except Exception:  # noqa: BLE001
        return False
    # 浏览器扩展面板（悬浮插件）写请求会带 chrome-extension:// Origin
    if parsed.scheme == "chrome-extension":
        return True
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").strip().lower()
    return bool(host and _PRIVATE_HOST_RE.match(host))
