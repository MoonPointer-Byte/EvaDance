"""模块配置：密钥脱敏读写、env 回退。

约定：
- MYSQL_* 永不落库
- Agent / 视频审核等业务密钥可存模块表（脱敏返回），空则回退 .env
- API 返回脱敏；保存时空 / ******** / **** 不覆盖旧密钥
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from backend.paths import PROJECT_ROOT

SECRET_PLACEHOLDER = "********"


def can_manage_shared_config(user: dict[str, Any] | None, *, module: str | None = None) -> bool:
    """Only a real, approved user of the requested business module may edit settings.

    Module settings require the relevant approved business module permission.
    Calls without a module retain legacy broker management authorization.
    """
    if not user or user.get("id") is None:
        return False
    capabilities = set(user.get("permissions") or [])
    if module == "video-review":
        return "tools.video-review" in capabilities
    if module == "xmp-creative":
        return "tools.xmp-creative" in capabilities
    return "eva.account.manage" in capabilities if module is None else False


def _settings_module(request) -> str | None:
    path = request.url.path
    if path == "/api/tools/video-review/settings" or path.startswith("/api/tools/video-review/settings/"):
        return "video-review"
    if path == "/api/tools/xmp-creative/settings" or path.startswith("/api/tools/xmp-creative/settings/"):
        return "xmp-creative"
    return None


def require_shared_config_manager(request) -> None:
    from fastapi import HTTPException
    module = _settings_module(request)
    if not module or not can_manage_shared_config(getattr(request.state, "user", None), module=module):
        raise HTTPException(403, "需要先获得对应业务模块权限才能修改配置")


def shared_config_response(payload: dict, request) -> dict:
    module = _settings_module(request)
    return {**payload, "configuration_scope": "company",
            "can_edit_shared": bool(module and can_manage_shared_config(
                getattr(request.state, "user", None), module=module))}
_MASK_KEEP_RE = re.compile(r"^(\*+|•+|·+|x{4,}|X{4,})$")


def mask_secret(value: str | None, *, keep_tail: int = 4) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) <= keep_tail:
        return SECRET_PLACEHOLDER
    return f"{SECRET_PLACEHOLDER}{text[-keep_tail:]}"


def is_secret_placeholder(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return True
    if text == SECRET_PLACEHOLDER:
        return True
    if _MASK_KEEP_RE.match(text):
        return True
    # 脱敏回传形态：********abcd
    if text.startswith(SECRET_PLACEHOLDER) and len(text) <= len(SECRET_PLACEHOLDER) + 8:
        return True
    return False


def should_keep_secret(incoming: Any) -> bool:
    """前端未改密钥（空或脱敏占位）→ 保留库中旧值。"""
    return is_secret_placeholder(incoming)


def pick_secret(incoming: Any, current: str | None, *env_keys: str) -> str:
    """更新时解析密钥：有明文则用明文；否则保留 current；再否则 env。"""
    if not should_keep_secret(incoming):
        return str(incoming).strip()
    cur = (current or "").strip()
    if cur:
        return cur
    return env_first(*env_keys)


def env_first(*keys: str) -> str:
    for key in keys:
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    return ""


def resolve_cred(
    db_value: str | None,
    *env_keys: str,
) -> str:
    text = (db_value or "").strip()
    if text:
        return text
    return env_first(*env_keys)


def public_secret_fields(secret: str | None) -> dict[str, Any]:
    text = (secret or "").strip()
    return {
        "masked": mask_secret(text) if text else "",
        "has_secret": bool(text),
    }


def module_data_dir(*parts: str) -> Path:
    """资源中心落盘根：data/<parts...>"""
    root = PROJECT_ROOT / "data"
    path = root.joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return path


def write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
