"""Safe, actionable model transport errors. No keys, prompts or responses in logs."""
from __future__ import annotations

import re

LABELS = {
    "dns": "模型API域名解析失败",
    "proxy": "模型API代理连接失败",
    "timeout": "模型API连接或响应超时",
    "tls": "模型API TLS证书或握手失败",
    "network": "模型API连接失败",
    "auth": "模型API Key无效或未授权",
    "model": "模型不存在或接口地址错误",
    "quota": "模型API额度不足",
    "rate_limit": "模型API限流",
    "server": "模型API服务端错误",
    "request": "模型API请求被拒绝",
    "invalid_response": "模型返回不完整或格式无效",
}
RETRYABLE = {"dns", "proxy", "timeout", "network", "rate_limit", "server"}


class ModelAPIError(RuntimeError):
    def __init__(self, kind, status=None):
        self.kind = kind
        self.status = status
        super().__init__(f"[{kind}] {LABELS[kind]}" + (f" (HTTP {status})" if status else ""))


def classify_error(exc=None, *, status=None, body=""):
    # Inspect text for classification only; never return upstream bodies or secrets.
    text = (str(exc or "") + " " + str(body or "")[:4000]).lower()
    if status is not None:
        if any(x in text for x in ("insufficient_quota", "quota_exceeded", "insufficient balance", "余额不足", "额度不足")) or status == 402:
            return ModelAPIError("quota", status)
        if status in (401, 403): return ModelAPIError("auth", status)
        if status == 404 or "model_not_found" in text: return ModelAPIError("model", status)
        if status == 408: return ModelAPIError("timeout", status)
        if status == 429: return ModelAPIError("rate_limit", status)
        if status >= 500: return ModelAPIError("server", status)
        return ModelAPIError("request", status)
    if any(x in text for x in ("nameresolutionerror", "getaddrinfo", "name or service not known", "nodename nor servname", "temporary failure in name resolution")):
        return ModelAPIError("dns")
    if "proxyerror" in text or "proxy" in type(exc).__name__.lower(): return ModelAPIError("proxy")
    if "ssl" in text or "certificate" in text or "tls" in text: return ModelAPIError("tls")
    if "timeout" in type(exc).__name__.lower() or "timed out" in text: return ModelAPIError("timeout")
    return ModelAPIError("network")


def error_kinds(text):
    return sorted(set(re.findall(r"\[(" + "|".join(LABELS) + r")\]", str(text or ""))))


def request_completion(session, base, body, next_key, *, attempts=4, sleep=None):
    import time
    import requests
    sleep = sleep or time.sleep
    last = ModelAPIError("network")
    for attempt in range(attempts):
        delay = min(20, 2 ** attempt + 1)
        try:
            response = session.post(base.rstrip("/") + "/chat/completions",
                                    headers={"Authorization": "Bearer " + next_key(), "Content-Type": "application/json"},
                                    json=body, timeout=(15, 120))
            if response.status_code == 200:
                try:
                    choice = response.json()["choices"][0]
                    content = choice["message"]["content"]
                    if not isinstance(content, str) or not content.strip() or choice.get("finish_reason") in ("length", "content_filter"):
                        raise ValueError("incomplete")
                    return content
                except (ValueError, KeyError, IndexError, TypeError):
                    raise ModelAPIError("invalid_response") from None
            last = classify_error(status=response.status_code, body=response.text)
            try: delay = min(30, max(1, float(response.headers.get("Retry-After", delay))))
            except (ValueError, TypeError): pass
        except requests.RequestException as exc:
            last = classify_error(exc)
        if last.kind not in RETRYABLE or attempt == attempts - 1:
            raise last
        sleep(delay)
    raise last
