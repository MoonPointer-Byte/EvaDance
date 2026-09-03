"""OpenAI-compatible Chat Completions 客户端（AGENT_LLM_*）。"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import requests

from project_env import load_dotenv


def llm_configured() -> bool:
    load_dotenv()
    key = (os.environ.get("AGENT_LLM_API_KEY") or "").strip()
    return bool(key)


def llm_settings() -> dict[str, str]:
    load_dotenv()
    base = (os.environ.get("AGENT_LLM_BASE_URL") or "https://api.openai.com/v1").strip().rstrip("/")
    model = (os.environ.get("AGENT_LLM_MODEL") or "gpt-4o-mini").strip()
    key = (os.environ.get("AGENT_LLM_API_KEY") or "").strip()
    return {"base_url": base, "model": model, "api_key": key}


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
