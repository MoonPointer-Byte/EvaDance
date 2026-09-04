"""LangGraph Runner：对接 Run 持久化 / 写确认 / 前端轨迹。"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from backend.plugins.agent_orchestrator.audit import persist_run
from backend.plugins.agent_orchestrator.executor import (
    _load_context,
    _store_context,
    confirm_run,
    execute_run,
)
from backend.plugins.agent_orchestrator.llm_client import llm_configured
from backend.plugins.agent_orchestrator.lg_graph import (
    build_graph,
    human,
    last_ai_text,
    sanitize_messages_for_llm,
)
from backend.plugins.agent_orchestrator.lg_tools import lc_name_to_tool
from backend.plugins.agent_orchestrator.planner import get_run, make_step, mock_plan, touch_run
from backend.plugins.agent_orchestrator.tools_catalog import get_tool, list_tools

# run_id -> langchain messages（跨 turn 会话）
_MSG_STORE: dict[str, list[Any]] = {}


def _ensure_loop(run: dict[str, Any]) -> dict[str, Any]:
    loop = run.setdefault(
        "loop",
        {
            "max_steps": 12,
            "iterations": 0,
            "interrupted": False,
            "stop_requested": False,
            "trajectory": [],
            "final_answer": None,
            "started_at": None,
            "conversation": [],
            "pending": None,
            "engine": "langgraph",
            "requirements": [],
        },
    )
    loop.setdefault("conversation", [])
    loop.setdefault("pending", None)
    loop.setdefault("requirements", [])
    loop["engine"] = "langgraph"
    return loop


def request_stop(run_id: str) -> dict[str, Any] | None:
    run = get_run(run_id)
    if not run:
        return None
    loop = _ensure_loop(run)
    loop["stop_requested"] = True
    run["execution_note"] = "已请求停止，将在当前节点结束后打断。"
    touch_run(run)
    persist_run(run, event="stop_requested")
    return run


def _mock_bootstrap(run: dict[str, Any]) -> dict[str, Any]:
    plan = mock_plan(run.get("message") or "")
    for s in plan.get("steps") or []:
        s["status"] = "planned"
    run["plan"] = plan
    run["mode"] = "react"
    run["status"] = "awaiting_user"
    run["execution_note"] = "未配置 LLM。已用规则生成计划，确认后可执行；配置 AGENT_LLM_* 后启用 LangGraph 闲聊+干活。"
    loop = _ensure_loop(run)
    loop["final_answer"] = plan.get("summary") or "已生成计划（规则）。"
    loop["pending"] = {
        "kind": "approve_plan",
        "question": "未配置 LLM。是否按规则计划执行只读步骤？",
        "options": ["执行", "先不执行"],
    }
    loop["trajectory"].append(
        {
            "thought": "LLM 未配置，回退规则规划",
            "action": "propose_plan",
            "observation": "awaiting_user:approve_plan",
            "final_answer": loop["final_answer"],
        }
    )
    touch_run(run)
    persist_run(run, event="langgraph_fallback_plan")
    return run


def _append_traj(loop: dict[str, Any], item: dict[str, Any]) -> None:
    loop.setdefault("trajectory", []).append(item)


def _sync_messages_from_result(run_id: str, messages: list[Any]) -> None:
    _MSG_STORE[run_id] = sanitize_messages_for_llm(list(messages))


def _apply_pause_to_run(
    run: dict[str, Any],
    pause: dict[str, Any],
    context: dict[str, Any],
) -> None:
    loop = _ensure_loop(run)
    plan = run.setdefault("plan", {})
    kind = pause.get("kind")

    if kind == "clarify":
        q = pause.get("question") or "请补充一下？"
        loop["pending"] = {
            "kind": "clarify",
            "question": q,
            "options": pause.get("options") or [],
        }
        loop["final_answer"] = q
        plan["summary"] = q
        run["status"] = "awaiting_user"
        run["execution_note"] = "需要你补充信息后继续。"
        _append_traj(
            loop,
            {
                "thought": "向用户追问",
                "action": "ask_user",
                "question": q,
                "options": pause.get("options") or [],
                "observation": "awaiting_user:clarify",
                "final_answer": q,
            },
        )
        (loop.setdefault("conversation", [])).append({"role": "assistant", "content": q})
        return

    if kind == "requirement":
        req = pause.get("requirement") or {}
        title = req.get("title") or "能力需求"
        body = (
            f"【需求】{title}\n"
            f"问题：{req.get('problem') or ''}\n"
            f"建议能力：{req.get('proposed_capability') or ''}\n"
        )
        criteria = req.get("acceptance_criteria") or []
        if criteria:
            body += "验收：\n" + "\n".join(f"- {c}" for c in criteria)
        loop.setdefault("requirements", []).append(req)
        q = pause.get("question") or "以上是需求草案，请确认或补充。"
        loop["pending"] = {
            "kind": "requirement",
            "question": q,
            "options": pause.get("options") or ["知道了", "我再补充一下需求"],
            "requirement": req,
        }
        loop["final_answer"] = body
        plan["summary"] = title
        run["status"] = "awaiting_user"
        run["execution_note"] = "现有工具不足，已整理能力需求供你确认。"
        _append_traj(
            loop,
            {
                "thought": "平台缺能力，提出需求",
                "action": "propose_requirement",
                "question": q,
                "requirement": req,
                "observation": "awaiting_user:requirement",
                "final_answer": body,
            },
        )
        (loop.setdefault("conversation", [])).append({"role": "assistant", "content": body})
        return

    if kind == "needs_confirmation":
        tool = str(pause.get("tool") or "")
        args = pause.get("args") if isinstance(pause.get("args"), dict) else {}
        step = make_step(tool, f"确认执行 {tool}", args)
        step["status"] = "awaiting_confirmation"
        step["result"] = pause.get("result") or {
            "ok": False,
            "needs_confirmation": True,
            "summary": pause.get("summary") or "写操作需确认",
        }
        plan.setdefault("steps", []).append(step)
        plan["needs_confirmation"] = True
        run["status"] = "awaiting_confirmation"
        run["execution_note"] = "写操作需你确认后才会执行。"
        _append_traj(
            loop,
            {
                "thought": "写操作等待确认",
                "action": "call_tool",
                "tool": tool,
                "args": args,
                "observation": "paused: needs_confirmation",
                "final_answer": None,
            },
        )
        _store_context(run, context)
        return


def run_react_loop(run_id: str, *, resume: bool = False) -> dict[str, Any] | None:
    """启动/继续 LangGraph（保持旧函数名兼容 routes）。"""
    run = get_run(run_id)
    if not run:
        return None

    if not llm_configured():
        if resume and run.get("status") == "awaiting_user":
            return run
        return _mock_bootstrap(run)

    loop = _ensure_loop(run)
    if loop.get("stop_requested") and not resume:
        loop["stop_requested"] = False
    if not resume:
        loop["interrupted"] = False
        if not loop.get("started_at"):
            loop["started_at"] = time.time()
        # 首轮：把用户原话写入 conversation，便于前端多轮展示
        conv = loop.setdefault("conversation", [])
        first = (run.get("message") or "").strip()
        if first and not any(c.get("role") == "user" for c in conv if isinstance(c, dict)):
            conv.insert(0, {"role": "user", "content": first})
    else:
        loop["stop_requested"] = False

    run["mode"] = "react"
    run["status"] = "running"
    run["execution_note"] = "LangGraph Agent 工作中…"
    plan = run.setdefault(
        "plan",
        {
            "goal": run.get("message") or "",
            "summary": "LangGraph Agent",
            "needs_confirmation": False,
            "steps": [],
            "planner": "langgraph",
            "available_tools": [t["name"] for t in list_tools()],
        },
    )
    plan["planner"] = "langgraph"
    touch_run(run)

    context = _load_context(run)

    def get_context() -> dict[str, Any]:
        return context

    def on_platform_step(tool_name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
        if result.get("needs_confirmation"):
            return
        step = make_step(tool_name, (get_tool(tool_name) or {}).get("description") or tool_name, args)
        step["status"] = "succeeded" if result.get("ok", True) else "failed"
        step["result"] = result
        if result.get("ok") is False and result.get("summary"):
            step["error"] = str(result.get("summary"))
        plan.setdefault("steps", []).append(step)
        _append_traj(
            loop,
            {
                "thought": f"调用 {tool_name}",
                "action": "call_tool",
                "tool": tool_name,
                "args": args,
                "observation": str(result.get("summary") or "")[:1200],
                "final_answer": None,
            },
        )
        _store_context(run, context)
        touch_run(run)
        persist_run(run, event="langgraph_tool")

    try:
        graph = build_graph(get_context=get_context, on_platform_step=on_platform_step)
    except Exception as exc:  # noqa: BLE001
        run["status"] = "failed"
        run["execution_note"] = f"LangGraph 初始化失败：{exc}"
        persist_run(run, event="langgraph_init_fail")
        return run

    messages = sanitize_messages_for_llm(list(_MSG_STORE.get(run_id) or []))
    if not messages:
        messages = [human(run.get("message") or "")]
    elif resume and messages and not isinstance(messages[-1], HumanMessage):
        # resume 且无新 human：从当前 messages 继续（例如确认写后）
        pass
    _MSG_STORE[run_id] = messages

    if loop.get("stop_requested"):
        loop["interrupted"] = True
        run["status"] = "interrupted"
        run["execution_note"] = "已打断。"
        persist_run(run, event="langgraph_interrupted")
        return run

    try:
        result = graph.invoke(
            {"messages": messages, "pause": None, "iterations": int(loop.get("iterations") or 0)},
            config={"recursion_limit": max(8, _max_steps_cfg() * 2)},
        )
    except Exception as exc:  # noqa: BLE001
        # 失败时也尽量把会话洗干净，避免下一轮继续 400
        try:
            _MSG_STORE[run_id] = sanitize_messages_for_llm(list(_MSG_STORE.get(run_id) or []))
        except Exception:  # noqa: BLE001
            pass
        run["status"] = "failed"
        run["execution_note"] = f"Agent 执行失败：{exc}"
        _append_traj(
            loop,
            {
                "thought": "执行失败",
                "action": "finish",
                "observation": str(exc),
                "final_answer": None,
            },
        )
        persist_run(run, event="langgraph_fail")
        return run

    out_msgs = list(result.get("messages") or [])
    _sync_messages_from_result(run_id, out_msgs)
    loop["iterations"] = int(result.get("iterations") or loop.get("iterations") or 0)

    pause = result.get("pause")
    if pause:
        _apply_pause_to_run(run, pause, context)
        _store_context(run, context)
        touch_run(run)
        persist_run(run, event=f"langgraph_pause_{pause.get('kind')}")
        return run

    if loop.get("stop_requested"):
        loop["interrupted"] = True
        run["status"] = "interrupted"
        run["execution_note"] = "已打断。"
        persist_run(run, event="langgraph_interrupted")
        return run

    answer = last_ai_text(out_msgs) or "好的，还有什么我可以帮你的？"
    (loop.setdefault("conversation", [])).append({"role": "assistant", "content": answer})
    loop["final_answer"] = answer
    plan["summary"] = answer[:500]

    # 模型若用纯文本提问而未调 ask_user：提升为 awaiting_user，前端弹出专用回复框
    if _looks_like_awaiting_question(answer):
        opts = _guess_question_options(answer)
        loop["pending"] = {
            "kind": "clarify",
            "question": answer,
            "options": opts,
        }
        run["status"] = "awaiting_user"
        run["execution_note"] = "请回答当前问题后继续。"
        _append_traj(
            loop,
            {
                "thought": "需要用户回答（由纯文本追问提升）",
                "action": "ask_user",
                "question": answer,
                "options": opts,
                "observation": "awaiting_user:clarify",
                "final_answer": answer,
            },
        )
        _store_context(run, context)
        touch_run(run)
        persist_run(run, event="langgraph_soft_ask")
        return run

    loop["pending"] = None
    run["status"] = "succeeded"
    run["execution_note"] = "本轮对话完成。"
    _append_traj(
        loop,
        {
            "thought": "自然语言回复",
            "action": "finish",
            "observation": None,
            "final_answer": answer,
        },
    )
    _store_context(run, context)
    touch_run(run)
    persist_run(run, event="langgraph_done")
    return run


def _looks_like_awaiting_question(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    # 寒暄 / 开放式收尾不算「必须回答才能继续」
    soft_bye = (
        "有什么可以帮",
        "还有什么",
        "随时问我",
        "随时告诉我",
        "需要再叫我",
        "祝你",
        "不客气",
    )
    if any(s in t for s in soft_bye):
        return False
    # 纯寒暄短句不算追问
    if len(t) < 12 and not any(m in t for m in ("？", "?")):
        return False
    markers = (
        "请问",
        "请选择",
        "请确认",
        "哪种",
        "哪一种",
        "哪一个",
        "还是",
        "是否",
        "要不要",
        "你要用",
        "告诉我",
        "补充一下",
        "确认一下",
        "先确认",
    )
    if any(m in t for m in markers):
        return True
    # 末尾问号且像在征求选择
    tail = t[-120:]
    return ("？" in tail or "?" in tail) and any(
        m in t for m in ("还是", "或", "选项", "策略", "选择", "哪")
    )


def _guess_question_options(text: str) -> list[str]:
    """从追问文本里抠常见策略/枚举作快捷按钮。"""
    import re

    found: list[str] = []
    for m in re.finditer(r"`([a-zA-Z_][\w-]{1,40})`", text or ""):
        v = m.group(1)
        if v not in found:
            found.append(v)
    for m in re.finditer(r"\*\*([^*]{1,40})\*\*", text or ""):
        v = m.group(1).strip()
        # 只要像标识符或短词
        if v and v not in found and (re.fullmatch(r"[\w\u4e00-\u9fff-]{1,24}", v) or "_" in v):
            found.append(v)
    # 常见策略名兜底
    for name in ("optimizer_weight", "revenue_share"):
        if name in (text or "") and name not in found:
            found.append(name)
    return found[:4]


def _max_steps_cfg() -> int:
    try:
        return max(1, min(24, int(os.environ.get("AGENT_REACT_MAX_STEPS") or "12")))
    except ValueError:
        return 12


def reply_to_run(run_id: str, message: str) -> dict[str, Any] | None:
    """用户回复追问 / 需求确认 / 或在同一会话继续闲聊干活。"""
    run = get_run(run_id)
    if not run:
        return None
    text = (message or "").strip()
    if not text:
        raise RuntimeError("回复不能为空")

    loop = _ensure_loop(run)
    pending = loop.get("pending")
    conv = loop.setdefault("conversation", [])
    first = (run.get("message") or "").strip()
    if first and not any(c.get("role") == "user" for c in conv if isinstance(c, dict)):
        conv.insert(0, {"role": "user", "content": first})
    conv.append({"role": "user", "content": text})

    # 无 LLM 的计划批准路径
    if not llm_configured() and isinstance(pending, dict) and pending.get("kind") == "approve_plan":
        loop["pending"] = None
        if any(k in text for k in ("不执行", "先不", "取消", "算了")):
            run["status"] = "succeeded"
            run["execution_note"] = "已保留计划，未执行。"
            loop["final_answer"] = "好的，先不执行。"
            persist_run(run, event="plan_rejected")
            return run
        executed = execute_run(run_id) or run
        return executed

    # 追加 human 消息到 LangGraph 会话（先补齐残缺 tool 对，再接用户话）
    msgs = sanitize_messages_for_llm(list(_MSG_STORE.get(run_id) or []))
    if not msgs:
        msgs = [human(run.get("message") or "")]
    msgs.append(human(text))
    _MSG_STORE[run_id] = msgs

    if isinstance(pending, dict):
        traj = loop.setdefault("trajectory", [])
        if traj and isinstance(traj[-1], dict):
            last = traj[-1]
            if str(last.get("observation") or "").startswith("awaiting_user"):
                last["observation"] = f"user_reply: {text[:500]}"
        loop["pending"] = None

        # 写确认不应走 reply；走 confirm API。若误用 reply 提示
        if pending.get("kind") == "needs_confirmation":
            raise RuntimeError("写操作请使用确认写入，而不是普通回复")

    touch_run(run)
    persist_run(run, event="user_reply")
    return run_react_loop(run_id, resume=True)


def continue_chat(run_id: str, message: str) -> dict[str, Any] | None:
    """同会话继续（闲聊或新任务），不要求 awaiting_user。"""
    run = get_run(run_id)
    if not run:
        return None
    if run.get("status") == "running":
        raise RuntimeError("Agent 正在执行中，请稍候或先停止")
    if run.get("status") == "awaiting_confirmation":
        raise RuntimeError("请先确认或取消写操作")
    return reply_to_run(run_id, message)
