"""Agent 聊天消息序列化：LangChain ↔ JSON（存 MySQL）。"""

from __future__ import annotations

import json
from typing import Any


def serialize_lc_messages(messages: list[Any] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages or []:
        cls = type(m).__name__
        content = getattr(m, "content", "")
        if isinstance(content, list):
            # multimodal blocks → 压成文本
            parts = []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    parts.append(str(block.get("text") or ""))
                else:
                    parts.append(str(block))
            content = "\n".join(parts)
        item: dict[str, Any] = {"type": cls, "content": str(content or "")}
        if cls == "AIMessage":
            tool_calls = getattr(m, "tool_calls", None) or []
            if tool_calls:
                item["tool_calls"] = tool_calls
        if cls == "ToolMessage":
            item["tool_call_id"] = str(getattr(m, "tool_call_id", "") or "")
            item["name"] = str(getattr(m, "name", "") or "")
        out.append(item)
    return out


def deserialize_lc_messages(rows: list[dict[str, Any]] | None) -> list[Any]:
    try:
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
    except ImportError:
        return []

    out: list[Any] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        typ = str(row.get("type") or "")
        content = row.get("content") or ""
        if typ in ("HumanMessage", "human"):
            out.append(HumanMessage(content=content))
        elif typ in ("AIMessage", "ai"):
            kwargs: dict[str, Any] = {"content": content}
            tc = row.get("tool_calls")
            if tc:
                kwargs["tool_calls"] = tc
            out.append(AIMessage(**kwargs))
        elif typ in ("ToolMessage", "tool"):
            out.append(
                ToolMessage(
                    content=content,
                    tool_call_id=str(row.get("tool_call_id") or "tool"),
                    name=str(row.get("name") or "tool"),
                )
            )
        elif typ in ("SystemMessage", "system"):
            out.append(SystemMessage(content=content))
        else:
            out.append(HumanMessage(content=str(content)))
    return out


def dumps_messages(messages: list[Any] | None) -> str:
    return json.dumps(serialize_lc_messages(messages), ensure_ascii=False, default=str)


def loads_messages(raw: Any) -> list[Any]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return deserialize_lc_messages(raw)
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(raw)
    except Exception:  # noqa: BLE001
        return []
    if isinstance(parsed, list):
        return deserialize_lc_messages(parsed)
    return []
