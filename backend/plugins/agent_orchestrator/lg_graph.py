"""LangGraph 状态图：闲聊 + 调平台工具 + 追问 + 提需求。"""

from __future__ import annotations

import json
import os
from typing import Annotated, Any, Literal, TypedDict

from typing_extensions import NotRequired

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from backend.plugins.agent_orchestrator.llm_client import llm_settings
from backend.plugins.agent_orchestrator.lg_tools import (
    build_control_tools,
    build_platform_tools,
    lc_name_to_tool,
    parse_control,
)
from backend.plugins.agent_orchestrator.tools_catalog import list_tools

SYSTEM_PROMPT = """你是 EvaDance 平台助手（类似 Cursor 里的 Agent）：既能自然闲聊，也能动手帮用户干活。

你的工作方式：
1. 闲聊、解释概念、讨论方案：直接用自然语言回复，不必强行调工具。
2. 用户要办实事：优先从「已注册平台工具」中选择并调用（自动化 / 数据工具 / 资源）。
3. 信息不够、需要用户做选择或补充：必须调用 ask_user（一次一个关键问题）。
   - 若有明确选项，把选项放进 options（如策略名、是/否）。
   - 严禁用普通聊天文本提问后结束本轮；凡是「等用户回答才能继续」的问题一律 ask_user。
4. 现有工具做不到：调用 propose_requirement，用需求文档口吻说明缺口、建议能力与验收标准。
   严禁假装调用不存在的工具，严禁编造执行成功结果。
5. 写飞书等高风险操作：可以发起对应写工具；系统会暂停等用户确认，你不要声称「已经写好」。
6. 用户说不要写飞书 / 先分析：禁止走写回类工具。
7. 端原生剧目分配请用 native_allocation.meta / native_allocation.dry_run；
   这与 assignment.*（MINIS 优化师分配）不是同一套能力。native 目前只做只读预览，禁止声称已写入飞书。

回复风格：简洁、直接、中文为主；干活时先简述你要做什么，再调工具。
"""


class GraphState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    pause: NotRequired[dict[str, Any] | None]
    iterations: NotRequired[int]


def _max_steps() -> int:
    try:
        return max(1, min(24, int(os.environ.get("AGENT_REACT_MAX_STEPS") or "12")))
    except ValueError:
        return 12


def _build_llm():
    cfg = llm_settings()
    if not cfg["api_key"]:
        raise RuntimeError("未配置 Agent LLM API Key（设置页或 AGENT_LLM_API_KEY）")
    return ChatOpenAI(
        model=cfg["model"],
        api_key=cfg["api_key"],
        base_url=cfg["base_url"],
        temperature=0.35,
        timeout=90,
        max_retries=1,
    )


def _tools_catalog_blurb() -> str:
    lines = ["【当前已注册工具】"]
    for t in list_tools():
        lines.append(
            f"- {t['name']} (risk={t.get('risk')}, plugin={t.get('plugin')}): {t.get('description')}"
        )
    lines.append(
        "另有控制工具：ask_user（追问）、propose_requirement（缺能力时写需求，勿假装有工具）。"
    )
    return "\n".join(lines)


def sanitize_messages_for_llm(messages: list[AnyMessage] | list[Any]) -> list[AnyMessage]:
    """补全缺失的 ToolMessage，避免 OpenAI/DeepSeek 400：
    assistant.tool_calls 后必须紧跟对应 tool_call_id 的 tool 消息。
    """
    msgs = list(messages or [])
    if not msgs:
        return []

    out: list[AnyMessage] = []
    i = 0
    while i < len(msgs):
        m = msgs[i]
        out.append(m)
        if isinstance(m, AIMessage) and m.tool_calls:
            needed: dict[str, str] = {}
            for call in m.tool_calls:
                if not isinstance(call, dict):
                    continue
                cid = str(call.get("id") or "").strip() or str(call.get("name") or "tool")
                needed[cid] = str(call.get("name") or "tool")

            j = i + 1
            while j < len(msgs) and isinstance(msgs[j], ToolMessage):
                tm = msgs[j]
                tid = str(getattr(tm, "tool_call_id", None) or "")
                needed.pop(tid, None)
                out.append(tm)
                j += 1

            for cid, name in needed.items():
                out.append(
                    ToolMessage(
                        content=json.dumps(
                            {
                                "ok": False,
                                "error": "tool_result_missing",
                                "summary": (
                                    f"工具 {name} 的结果缺失（可能因达到步数上限或会话中断），"
                                    "已自动补全占位，请根据用户最新消息继续。"
                                ),
                            },
                            ensure_ascii=False,
                        ),
                        tool_call_id=cid,
                        name=name,
                    )
                )
            i = j
            continue
        i += 1
    return out


def build_graph(*, get_context, on_platform_step=None):
    """编译 LangGraph。get_context() 返回可变 context dict。"""
    control = build_control_tools()
    platform = build_platform_tools(get_context=get_context, on_step=on_platform_step)
    tools = control + platform
    tools_by_name = {t.name: t for t in tools}
    llm = _build_llm().bind_tools(tools)

    def agent_node(state: GraphState) -> dict[str, Any]:
        msgs = sanitize_messages_for_llm(list(state.get("messages") or []))
        # 每轮带上工具目录，避免模型遗忘
        sys = SystemMessage(content=SYSTEM_PROMPT + "\n\n" + _tools_catalog_blurb())
        # 若已有 system，替换首条；否则插入
        if msgs and isinstance(msgs[0], SystemMessage):
            invoke_msgs = [sys, *msgs[1:]]
        else:
            invoke_msgs = [sys, *msgs]
        resp = llm.invoke(invoke_msgs)
        return {"messages": [resp], "iterations": int(state.get("iterations") or 0) + 1}

    def tools_node(state: GraphState) -> dict[str, Any]:
        last = state["messages"][-1]
        if not isinstance(last, AIMessage) or not last.tool_calls:
            return {"pause": None}

        out_messages: list[AnyMessage] = []
        pause: dict[str, Any] | None = None

        for call in last.tool_calls:
            name = call.get("name") or ""
            args = call.get("args") if isinstance(call.get("args"), dict) else {}
            call_id = call.get("id") or name
            tool = tools_by_name.get(name)
            if not tool:
                out_messages.append(
                    ToolMessage(
                        content=json.dumps(
                            {"error": f"未知工具 {name}"},
                            ensure_ascii=False,
                        ),
                        tool_call_id=call_id,
                    )
                )
                continue
            try:
                # 过滤 None 参数
                clean = {k: v for k, v in args.items() if v is not None}
                raw = tool.invoke(clean)
                content = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str)
            except Exception as exc:  # noqa: BLE001
                content = json.dumps({"error": str(exc)}, ensure_ascii=False)

            out_messages.append(ToolMessage(content=content, tool_call_id=call_id, name=name))

            ctrl = parse_control(content)
            if not ctrl:
                continue
            kind = ctrl.get("__control__")
            if kind == "ask_user" and pause is None:
                pause = {
                    "kind": "clarify",
                    "question": ctrl.get("question") or "请补充一下？",
                    "options": ctrl.get("options") or [],
                }
            elif kind == "propose_requirement" and pause is None:
                pause = {
                    "kind": "requirement",
                    "question": "以上是能力缺口需求草案，你可补充修改意见，或回复「知道了」继续。",
                    "options": ["知道了", "我再补充一下需求"],
                    "requirement": {
                        "title": ctrl.get("title"),
                        "problem": ctrl.get("problem"),
                        "proposed_capability": ctrl.get("proposed_capability"),
                        "acceptance_criteria": ctrl.get("acceptance_criteria") or [],
                        "related_existing": ctrl.get("related_existing") or [],
                    },
                }
            elif kind == "needs_confirmation" and pause is None:
                pause = {
                    "kind": "needs_confirmation",
                    "tool": ctrl.get("tool") or lc_name_to_tool(name),
                    "args": ctrl.get("args") or {},
                    "summary": ctrl.get("summary") or "写操作需确认",
                    "result": ctrl.get("result") or {},
                }

        return {"messages": out_messages, "pause": pause}

    def route_after_agent(state: GraphState) -> Literal["tools", "end"]:
        last = state["messages"][-1] if state.get("messages") else None
        # 只要有 tool_calls，必须先跑 tools 补齐 ToolMessage，否则下一轮会 400
        if isinstance(last, AIMessage) and last.tool_calls:
            return "tools"
        if int(state.get("iterations") or 0) >= _max_steps():
            return "end"
        return "end"

    def route_after_tools(state: GraphState) -> Literal["agent", "end"]:
        if state.get("pause"):
            return "end"
        if int(state.get("iterations") or 0) >= _max_steps():
            return "end"
        return "agent"

    g = StateGraph(GraphState)
    g.add_node("agent", agent_node)
    g.add_node("tools", tools_node)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "end": END})
    g.add_conditional_edges("tools", route_after_tools, {"agent": "agent", "end": END})
    return g.compile()


def last_ai_text(messages: list[AnyMessage]) -> str | None:
    for m in reversed(messages or []):
        if isinstance(m, AIMessage) and not m.tool_calls:
            text = m.content
            if isinstance(text, str) and text.strip():
                return text.strip()
            if isinstance(text, list):
                parts = []
                for p in text:
                    if isinstance(p, dict) and p.get("type") == "text":
                        parts.append(str(p.get("text") or ""))
                    elif isinstance(p, str):
                        parts.append(p)
                joined = "".join(parts).strip()
                if joined:
                    return joined
    return None


def human(content: str) -> HumanMessage:
    return HumanMessage(content=content)
