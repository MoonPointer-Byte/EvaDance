"""OpenAI-compatible Chat Completions 客户端（AGENT_LLM_*）。

API Key 仅来自 .env；base_url / model / 步进上限可读 ag_settings。
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import requests

from project_env import load_dotenv


def _ag_public_or_env() -> dict[str, Any]:
    try:
        from backend.db import ensure_schema, execute, fetchone
        from backend.services.module_settings import env_first
        from datetime import datetime

        ensure_schema()
        row = fetchone("SELECT * FROM ag_settings WHERE id = 1")
        if not row:
            execute(
                """
                INSERT INTO ag_settings (id, llm_base_url, llm_model, react_max_steps, react_timeout_sec, updated_at)
                VALUES (1, %s, %s, %s, %s, %s)
                """,
                (
                    env_first("AGENT_LLM_BASE_URL") or "https://api.deepseek.com/v1",
                    env_first("AGENT_LLM_MODEL") or "deepseek-chat",
                    int(env_first("AGENT_REACT_MAX_STEPS") or "12"),
                    int(env_first("AGENT_REACT_TIMEOUT_SEC") or "300"),
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            row = fetchone("SELECT * FROM ag_settings WHERE id = 1") or {}
        return row
    except Exception:  # noqa: BLE001
        return {}


def llm_configured() -> bool:
    load_dotenv()
    key = (os.environ.get("AGENT_LLM_API_KEY") or "").strip()
    return bool(key)


def llm_settings() -> dict[str, str]:
    load_dotenv()
    row = _ag_public_or_env()
    base = (
        (row.get("llm_base_url") or "").strip()
        or (os.environ.get("AGENT_LLM_BASE_URL") or "https://api.openai.com/v1").strip()
    ).rstrip("/")
    model = (
        (row.get("llm_model") or "").strip()
        or (os.environ.get("AGENT_LLM_MODEL") or "gpt-4o-mini").strip()
    )
    key = (os.environ.get("AGENT_LLM_API_KEY") or "").strip()
    return {"base_url": base, "model": model, "api_key": key}


def ag_settings_public() -> dict[str, Any]:
    row = _ag_public_or_env()
    load_dotenv()
    return {
        "llm_base_url": (row.get("llm_base_url") or os.environ.get("AGENT_LLM_BASE_URL") or "").strip(),
        "llm_model": (row.get("llm_model") or os.environ.get("AGENT_LLM_MODEL") or "").strip(),
        "react_max_steps": int(row.get("react_max_steps") or 12),
        "react_timeout_sec": int(row.get("react_timeout_sec") or 300),
        "has_api_key": bool((os.environ.get("AGENT_LLM_API_KEY") or "").strip()),
        "api_key_note": "AGENT_LLM_API_KEY 仅存 .env，不落库",
    }


def update_ag_settings(
    *,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
    react_max_steps: int | None = None,
    react_timeout_sec: int | None = None,
) -> dict[str, Any]:
    from backend.db import execute
    from datetime import datetime

    row = _ag_public_or_env()
    base = llm_base_url if llm_base_url is not None else (row.get("llm_base_url") or "")
    model = llm_model if llm_model is not None else (row.get("llm_model") or "")
    steps = react_max_steps if react_max_steps is not None else int(row.get("react_max_steps") or 12)
    timeout = react_timeout_sec if react_timeout_sec is not None else int(row.get("react_timeout_sec") or 300)
    execute(
        """
        UPDATE ag_settings
        SET llm_base_url=%s, llm_model=%s, react_max_steps=%s, react_timeout_sec=%s, updated_at=%s
        WHERE id=1
        """,
        (str(base).strip(), str(model).strip(), max(1, int(steps)), max(30, int(timeout)), datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    return ag_settings_public()


def chat_completion(
    *,
    system: str,
    user: str,
    temperature: float = 0.2,
    timeout: float = 45.0,
) -> str:
    """调用 /chat/completions，返回 assistant 文本。未配置或失败抛 RuntimeError。"""
    cfg = llm_settings()
    if not cfg["api_key"]:
        raise RuntimeError("未配置 AGENT_LLM_API_KEY")

    url = f"{cfg['base_url']}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": cfg["model"],
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
    }
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.RequestException as exc:
        raise RuntimeError(f"LLM 请求失败: {exc}") from exc

    if resp.status_code >= 400:
        # 部分兼容网关不支持 response_format，再试一次
        if resp.status_code in (400, 422) and "response_format" in (resp.text or ""):
            payload.pop("response_format", None)
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        if resp.status_code >= 400:
            raise RuntimeError(f"LLM HTTP {resp.status_code}: {resp.text[:400]}")

    data = resp.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"LLM 响应格式异常: {data!r}"[:400]) from exc
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("LLM 返回空内容")
    return content.strip()


def extract_json_object(text: str) -> dict[str, Any]:
    """从模型输出中解析 JSON 对象（允许包裹 markdown code fence）。"""
    raw = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw, re.IGNORECASE)
    if fence:
        raw = fence.group(1).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # 截取首尾花括号
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            raise RuntimeError("无法从 LLM 输出解析 JSON")
        data = json.loads(raw[start : end + 1])
    if not isinstance(data, dict):
        raise RuntimeError("LLM JSON 根节点必须是对象")
    return data
