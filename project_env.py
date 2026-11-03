"""从 .env 加载隐私配置，并覆盖 config.yaml 中的敏感字段。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

_ENV_LOADED = False
_BOOTSTRAP_ENV: dict[str, str] = {}

# 项目根目录（本文件所在目录）
PROJECT_ROOT = Path(__file__).resolve().parent


def load_dotenv(env_path: str | Path | None = None) -> None:
    """加载 .env 到进程环境（可重复调用，仅首次真正读取）。

    使用 override=True：本地 .env 优先于进程里可能残留的空变量
   （例如 IDE/shell 里导出了空的 AGENT_LLM_API_KEY）。
    """
    global _BOOTSTRAP_ENV, _ENV_LOADED
    if _ENV_LOADED:
        return
    path = Path(env_path) if env_path else PROJECT_ROOT / ".env"
    if path.exists():
        try:
            from dotenv import load_dotenv as _load

            _load(path, override=True)
        except ImportError:
            # 无 python-dotenv 时手动解析 KEY=VALUE
            for raw in path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key:
                    os.environ[key] = value
    # Freeze the environment as it existed immediately after bootstrap. Module
    # settings must not turn later process-global mutations into another
    # module's request configuration.
    _BOOTSTRAP_ENV = {
        str(key): str(value)
        for key, value in os.environ.items()
        if str(key).startswith(("SATORI_", "BI_"))
    }
    _ENV_LOADED = True


def bootstrap_env_first(*keys: str) -> str:
    """Return a value from the immutable post-.env bootstrap snapshot."""
    load_dotenv()
    for key in keys:
        value = (_BOOTSTRAP_ENV.get(key) or "").strip()
        if value:
            return value
    return ""


def _env(key: str, default: str | None = None) -> str | None:
    value = os.environ.get(key)
    if value is None or str(value).strip() == "":
        return default
    return str(value).strip()


def apply_env_overrides(config: dict[str, Any]) -> dict[str, Any]:
    """用环境变量覆盖 BI / 飞书等敏感字段。空值不覆盖。"""
    load_dotenv()

    base_url = _env("SATORI_BASE_URL") or _env("BI_BASE_URL")
    if base_url:
        config["base_url"] = base_url

    email = _env("SATORI_EMAIL") or _env("BI_EMAIL")
    if email:
        config["email"] = email

    password = _env("SATORI_PASSWORD") or _env("BI_PASSWORD")
    if password:
        config["password"] = password

    session_cookie = _env("SATORI_SESSION_COOKIE") or _env("BI_SESSION_COOKIE")
    if session_cookie:
        config["session_cookie"] = session_cookie

    dashboard_url = _env("SATORI_DASHBOARD_URL") or _env("BI_DASHBOARD_URL")
    if dashboard_url:
        config["dashboard_url"] = dashboard_url

    feishu = config.setdefault("feishu", {})
    app_id = _env("FEISHU_APP_ID")
    if app_id:
        feishu["app_id"] = app_id
    app_secret = _env("FEISHU_APP_SECRET")
    if app_secret:
        feishu["app_secret"] = app_secret
    bitable_url = _env("FEISHU_BITABLE_URL")
    if bitable_url:
        feishu["bitable_url"] = bitable_url

    return config
