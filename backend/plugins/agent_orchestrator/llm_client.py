"""OpenAI-compatible Chat Completions 客户端（中转站 / AGENT_LLM_*）。

base_url / model / api_key 读 ag_settings，空则回退 .env；支持 GET /models 拉列表。
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

import requests

from project_env import load_dotenv

DEFAULT_BASE_URL = "https://api.exchangetoken.ai/v1"
DEFAULT_MODEL = "gemini-3.5-flash-lite"


def _ensure_ag_settings() -> dict[str, Any]:
    from backend.db import ensure_schema, execute, fetchone
    from backend.services.module_settings import env_first

    ensure_schema()
    try:
        execute(
            "ALTER TABLE ag_settings ADD COLUMN llm_api_key VARCHAR(512) NOT NULL DEFAULT '' "
            "AFTER llm_model"
        )
    except Exception:  # noqa: BLE001
        pass

    row = fetchone("SELECT * FROM ag_settings WHERE id = 1")
    if not row:
        execute(
            """
            INSERT INTO ag_settings
              (id, llm_base_url, llm_model, llm_api_key, react_max_steps, react_timeout_sec, updated_at)
            VALUES (1, %s, %s, %s, %s, %s, %s)
            """,
            (
                env_first("AGENT_LLM_BASE_URL") or DEFAULT_BASE_URL,
                env_first("AGENT_LLM_MODEL") or DEFAULT_MODEL,
                env_first("AGENT_LLM_API_KEY") or "",
                int(env_first("AGENT_REACT_MAX_STEPS") or "12"),
                int(env_first("AGENT_REACT_TIMEOUT_SEC") or "300"),
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        row = fetchone("SELECT * FROM ag_settings WHERE id = 1") or {}
    return row


def _ag_public_or_env() -> dict[str, Any]:
    try:
        return _ensure_ag_settings()
    except Exception:  # noqa: BLE001
        return {}


def llm_configured() -> bool:
    cfg = llm_settings()
    return bool(cfg.get("api_key"))


def llm_settings() -> dict[str, str]:
    load_dotenv()
    from backend.services.module_settings import resolve_cred

    row = _ag_public_or_env()
    base = (
        resolve_cred(row.get("llm_base_url"), "AGENT_LLM_BASE_URL") or DEFAULT_BASE_URL
    ).rstrip("/")
    model = resolve_cred(row.get("llm_model"), "AGENT_LLM_MODEL") or DEFAULT_MODEL
    key = resolve_cred(row.get("llm_api_key"), "AGENT_LLM_API_KEY")
    return {"base_url": base, "model": model, "api_key": key}


def ag_settings_public() -> dict[str, Any]:
    from backend.services.module_settings import SECRET_PLACEHOLDER, public_secret_fields, resolve_cred

    row = _ag_public_or_env()
    load_dotenv()
    resolved_key = resolve_cred(row.get("llm_api_key"), "AGENT_LLM_API_KEY")
    key_info = public_secret_fields(resolved_key)
    return {
        "llm_base_url": resolve_cred(row.get("llm_base_url"), "AGENT_LLM_BASE_URL") or DEFAULT_BASE_URL,
        "llm_model": resolve_cred(row.get("llm_model"), "AGENT_LLM_MODEL") or DEFAULT_MODEL,
        "llm_api_key_masked": key_info["masked"] or SECRET_PLACEHOLDER,
        "react_max_steps": int(row.get("react_max_steps") or 12),
        "react_timeout_sec": int(row.get("react_timeout_sec") or 300),
        "has_api_key": bool(key_info["has_secret"]),
        "api_key_note": "与视频审核相同：中转站 Base URL + Key；可拉模型列表自选。Key 可存库，亦回退 .env AGENT_LLM_API_KEY。",
    }


def update_ag_settings(
    *,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
    llm_api_key: str | None = None,
    react_max_steps: int | None = None,
    react_timeout_sec: int | None = None,
) -> dict[str, Any]:
    from backend.db import execute
    from backend.services.module_settings import pick_secret

    row = _ensure_ag_settings()
    base = llm_base_url if llm_base_url is not None else (row.get("llm_base_url") or "")
    model = llm_model if llm_model is not None else (row.get("llm_model") or "")
    steps = react_max_steps if react_max_steps is not None else int(row.get("react_max_steps") or 12)
    timeout = react_timeout_sec if react_timeout_sec is not None else int(row.get("react_timeout_sec") or 300)
    key = pick_secret(llm_api_key, row.get("llm_api_key"), "AGENT_LLM_API_KEY")
    execute(
        """
        UPDATE ag_settings
        SET llm_base_url=%s, llm_model=%s, llm_api_key=%s,
            react_max_steps=%s, react_timeout_sec=%s, updated_at=%s
        WHERE id=1
        """,
        (
            str(base).strip() or DEFAULT_BASE_URL,
            str(model).strip() or DEFAULT_MODEL,
            key,
            max(1, int(steps)),
            max(30, int(timeout)),
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )
    return ag_settings_public()


def list_provider_models(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """从中转站 OpenAI 兼容接口 GET /models 拉取可选模型。"""
    from backend.services.module_settings import pick_secret, resolve_cred

    row = _ensure_ag_settings()
    base = (base_url if base_url is not None else None) or resolve_cred(
        row.get("llm_base_url"), "AGENT_LLM_BASE_URL"
    ) or DEFAULT_BASE_URL
    base = str(base).strip().rstrip("/")
    if not base:
        raise RuntimeError("请先填写 LLM Base URL")

    key = pick_secret(api_key, row.get("llm_api_key"), "AGENT_LLM_API_KEY")
    if not key:
        key = resolve_cred(None, "AGENT_LLM_API_KEY")
    if not key:
        raise RuntimeError("请先配置 API Key，再拉取模型列表")

    url = f"{base}/models"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": "EvaDance-agent/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
        except Exception:  # noqa: BLE001
            detail = str(exc)
        raise RuntimeError(f"拉取模型失败 HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接中转站: {exc.reason}") from exc

    if status >= 400:
        raise RuntimeError(f"拉取模型失败 HTTP {status}: {raw[:400]}")

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"中转站返回非 JSON: {raw[:200]}") from exc

    items: list[str] = []
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, list):
        for row_m in data:
            if isinstance(row_m, dict):
                mid = str(row_m.get("id") or row_m.get("model") or "").strip()
                if mid:
                    items.append(mid)
            elif isinstance(row_m, str) and row_m.strip():
                items.append(row_m.strip())
    elif isinstance(payload, dict) and isinstance(payload.get("models"), list):
        for row_m in payload["models"]:
            if isinstance(row_m, str) and row_m.strip():
                items.append(row_m.strip())
            elif isinstance(row_m, dict):
                mid = str(row_m.get("id") or row_m.get("name") or "").strip()
                if mid:
                    items.append(mid)

    seen: set[str] = set()
    uniq: list[str] = []
    for m in items:
        if m not in seen:
            seen.add(m)
            uniq.append(m)
    uniq.sort(key=lambda s: s.lower())

    current = resolve_cred(row.get("llm_model"), "AGENT_LLM_MODEL") or DEFAULT_MODEL
    return {
        "ok": True,
        "base_url": base,
        "count": len(uniq),
        "items": uniq,
        "current": current,
    }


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
        raise RuntimeError("未配置 Agent LLM API Key（设置页或 AGENT_LLM_API_KEY）")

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
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            raise RuntimeError("无法从 LLM 输出解析 JSON")
        data = json.loads(raw[start : end + 1])
    if not isinstance(data, dict):
        raise RuntimeError("LLM JSON 根节点必须是对象")
    return data
