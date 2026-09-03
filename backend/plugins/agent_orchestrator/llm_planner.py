"""LLM Planner：输出受控工具计划；失败回退 mock_plan。"""

from __future__ import annotations

import json
from typing import Any

from backend.plugins.agent_orchestrator.llm_client import (
    chat_completion,
    extract_json_object,
    llm_configured,
    llm_settings,
)
from backend.plugins.agent_orchestrator.planner import make_step, mock_plan
from backend.plugins.agent_orchestrator.tools_catalog import get_tool, list_tools

_SYSTEM = """你是 EvaDance 平台 Agent 的规划器。
根据用户任务，只输出 JSON 对象（不要其它文字），结构如下：
{
  "goal": "一句话目标",
  "summary": "计划摘要",
  "steps": [
    {"tool": "工具名", "title": "步骤标题", "args": {}}
  ]
}

硬性规则：
1. tool 只能使用白名单中的 name，禁止发明工具。
2. 用户明确不要写飞书 / 先分析时，禁止使用 assignment.apply。
3. 需要写回飞书时，必须先有 assignment.analyze，建议再加 assignment.preview_write，最后才是 assignment.apply。
4. 步骤尽量少而准，通常 1～5 步。
5. args 只能包含该工具允许的字段；不确定就用 {}。
"""


def _tools_prompt_block() -> str:
    lines = []
    for t in list_tools():
        lines.append(
            f"- {t['name']} (risk={t.get('risk')}): {t.get('description')}"
            f" args={json.dumps(t.get('args_schema') or {}, ensure_ascii=False)}"
        )
    return "\n".join(lines)


def _normalize_llm_plan(raw: dict[str, Any], message: str) -> dict[str, Any]:
    steps_in = raw.get("steps") or []
    if not isinstance(steps_in, list) or not steps_in:
        raise RuntimeError("LLM 计划缺少 steps")

    steps: list[dict[str, Any]] = []
    for item in steps_in:
        if not isinstance(item, dict):
            continue
        tool = str(item.get("tool") or "").strip()
        meta = get_tool(tool)
        if not meta:
            # 丢弃未注册工具，防止模型越权
            continue
        title = str(item.get("title") or meta.get("description") or tool).strip()
        args = item.get("args") if isinstance(item.get("args"), dict) else {}
        # 只保留 schema 里声明过的键（若 schema 有 properties）
        props = ((meta.get("args_schema") or {}).get("properties") or {})
        if props:
            args = {k: v for k, v in args.items() if k in props}
        steps.append(make_step(tool, title, args))

    if not steps:
        raise RuntimeError("LLM 计划中无合法白名单工具")

    # 安全闸：用户否定写飞书时剔除 apply
    text = message or ""
    if any(k in text for k in ("不要写", "不写飞书", "别写飞书", "先分析")):
        steps = [s for s in steps if s.get("tool") != "assignment.apply"]

    if not steps:
        # 过滤后为空时给只读分析兜底，避免整份计划作废
        steps = [
            make_step("assignment.analyze", "运行优化师分配分析（不写飞书）", {"strategy": "optimizer_weight"})
        ]

    # 写回前强制保证有 analyze
    tools = [s.get("tool") for s in steps]
    if "assignment.apply" in tools and "assignment.analyze" not in tools:
        steps.insert(
            0,
            make_step("assignment.analyze", "运行优化师分配分析（写回前置）", {"strategy": "optimizer_weight"}),
        )

    needs_confirmation = any(s.get("risk") in ("write", "destructive") for s in steps)
    goal = str(raw.get("goal") or text or "平台任务").strip()
    summary = str(raw.get("summary") or "").strip()
    if not summary:
        summary = f"已规划 {len(steps)} 步" + (
            "；含写操作，执行前需确认" if needs_confirmation else "（均为只读或可安全预览）"
        )

    cfg = llm_settings()
    return {
        "goal": goal,
        "summary": summary,
        "needs_confirmation": needs_confirmation,
        "steps": steps,
        "available_tools": [t["name"] for t in list_tools()],
        "planner": f"llm:{cfg['model']}",
    }


def llm_plan(message: str) -> dict[str, Any]:
    user = (
        f"用户任务：\n{message.strip()}\n\n"
        f"可用工具白名单：\n{_tools_prompt_block()}\n\n"
        "请输出 JSON 计划。"
    )
    content = chat_completion(system=_SYSTEM, user=user)
    raw = extract_json_object(content)
    return _normalize_llm_plan(raw, message)


def build_plan(message: str) -> dict[str, Any]:
    """优先 LLM；未配置或失败则 mock_rules。"""
    if not llm_configured():
        plan = mock_plan(message)
        plan["planner_fallback"] = None
        return plan
    try:
        plan = llm_plan(message)
        plan["planner_fallback"] = None
        return plan
    except Exception as exc:  # noqa: BLE001
        plan = mock_plan(message)
        plan["planner"] = "mock_rules"
        plan["planner_fallback"] = f"LLM 失败，已回退规则规划：{exc}"
        return plan


def planner_status() -> dict[str, Any]:
    cfg = llm_settings()
    configured = llm_configured()
    return {
        "mode": "llm" if configured else "mock",
        "configured": configured,
        "base_url": cfg["base_url"] if configured else None,
        "model": cfg["model"] if configured else None,
        "note": (
            "已配置 AGENT_LLM_*，规划将调用模型；失败自动回退 mock_rules"
            if configured
            else "未配置 AGENT_LLM_API_KEY，使用 mock_rules"
        ),
    }
