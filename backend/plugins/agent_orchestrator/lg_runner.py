"""LangGraph Runner：对接 Run 持久化 / 写确认 / 前端轨迹。"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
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
    last_ai_text_since_last_human,
    sanitize_messages_for_llm,
)
from backend.plugins.agent_orchestrator.lg_tools import lc_name_to_tool
from backend.plugins.agent_orchestrator.planner import get_run, make_step, mock_plan, touch_run
from backend.plugins.agent_orchestrator.tools_catalog import get_tool, list_tools

# run_id -> langchain messages（跨 turn 会话）
_MSG_STORE: dict[str, list[Any]] = {}
# 本进程正在 invoke 的 run，避免 get_run 恢复逻辑误杀
_ACTIVE_RUNS: set[str] = set()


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
    # 若已不在跑（卡死遗留），立即落成 interrupted，避免侧栏一直「执行中」
    if run.get("status") == "running":
        run["execution_note"] = "已请求停止，将在当前节点结束后打断。"
    else:
        run["execution_note"] = "已记录停止请求。"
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

    if kind == "interrupted":
        loop["interrupted"] = True
        loop["stop_requested"] = False
        loop["pending"] = None
        run["status"] = "interrupted"
        run["execution_note"] = "已按你的请求停止。"
        _append_traj(
            loop,
            {
                "thought": "用户停止",
                "action": "stop",
                "observation": "interrupted",
                "final_answer": None,
            },
        )
        return


def recover_stale_running(run: dict[str, Any]) -> dict[str, Any]:
    """刷新/轮询时把卡死的 running 解开（进程重启或超时后不再有执行线程）。"""
    if run.get("status") != "running":
        return run
    rid = str(run.get("id") or "")
    if rid and rid in _ACTIVE_RUNS:
        return run
    loop = _ensure_loop(run)
    stale_sec = 300
    try:
        from backend.plugins.agent_orchestrator.llm_client import ag_settings_public

        stale_sec = max(60, int(ag_settings_public().get("react_timeout_sec") or 300))
    except Exception:  # noqa: BLE001
        pass

    updated = run.get("updated_at") or run.get("created_at") or ""
    age = None
    if updated:
        try:
            # 支持带 Z 的 ISO
            ts = datetime.fromisoformat(str(updated).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - ts).total_seconds()
        except Exception:  # noqa: BLE001
            age = None

    if age is None:
        return run

    # 超时：或已请求停止却长时间未收尾（执行线程已死）
    stuck_after_stop = bool(loop.get("stop_requested") and age > 45)
    timed_out = age > stale_sec
    if not (stuck_after_stop or timed_out):
        return run

    loop["interrupted"] = True
    loop["stop_requested"] = False
    run["status"] = "interrupted"
    run["execution_note"] = (
        "已打断（停止请求后未收尾，或执行超时/进程中断）。可点继续或发新消息。"
    )
    touch_run(run)
    persist_run(run, event="recover_stale_running")
    return run


def clear_msg_store(run_id: str) -> None:
    _MSG_STORE.pop(run_id, None)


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
    # 本轮沿用设置页步数；允许 loop.max_steps 覆盖（routes /loop body）
    cfg_steps, cfg_timeout = _react_limits_cfg()
    if not loop.get("max_steps"):
        loop["max_steps"] = cfg_steps
    max_steps = max(1, min(24, int(loop.get("max_steps") or cfg_steps)))
    loop["max_steps"] = max_steps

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
        # 用户主动「继续」时清掉上一轮停止标记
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
    persist_run(run, event="langgraph_start")

    context = _load_context(run)

    def get_context() -> dict[str, Any]:
        return context

    def should_stop() -> bool:
        # request_stop 改的是同一份 loop dict
        return bool(loop.get("stop_requested"))

    def on_progress(phase: str, detail: str) -> None:
        run["execution_note"] = detail or run.get("execution_note") or "工作中…"
        loop["progress"] = {"phase": phase, "detail": detail, "at": time.time()}
        touch_run(run)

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
        graph = build_graph(
            get_context=get_context,
            on_platform_step=on_platform_step,
            should_stop=should_stop,
            max_steps=max_steps,
            llm_timeout=max(30, min(180, cfg_timeout // 3 if cfg_timeout >= 90 else 90)),
            on_progress=on_progress,
        )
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

    if should_stop():
        loop["interrupted"] = True
        loop["stop_requested"] = False
        run["status"] = "interrupted"
        run["execution_note"] = "已打断。"
        persist_run(run, event="langgraph_interrupted")
        return run

    _ACTIVE_RUNS.add(run_id)
    try:
        result = graph.invoke(
            {"messages": messages, "pause": None, "iterations": int(loop.get("iterations") or 0)},
            config={"recursion_limit": max(8, max_steps * 2)},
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
    finally:
        _ACTIVE_RUNS.discard(run_id)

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

    if should_stop() or loop.get("stop_requested"):
        loop["interrupted"] = True
        loop["stop_requested"] = False
        run["status"] = "interrupted"
        run["execution_note"] = "已打断。"
        persist_run(run, event="langgraph_interrupted")
        return run

    # 只取本轮用户话之后的助手正文，避免步数用尽时把更早的寒暄重新贴进对话
    answer = last_ai_text_since_last_human(out_msgs)
    if not answer:
        recent_tools = [
            s.get("tool")
            for s in (plan.get("steps") or [])[-3:]
            if isinstance(s, dict) and s.get("tool")
        ]
        if recent_tools:
            answer = (
                "本轮已调用工具（"
                + "、".join(str(t) for t in recent_tools)
                + "），但未生成最终说明。请再发一条消息让我继续原任务。"
            )
        else:
            answer = "好的，请继续说你的需求，或补充刚才问题的细节。"
    (loop.setdefault("conversation", [])).append({"role": "assistant", "content": answer})
    loop["final_answer"] = answer
    plan["summary"] = answer[:500]

    # 仅当模型显式调用 ask_user / propose_requirement / 写确认 时才 awaiting_user。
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


def _max_steps_cfg() -> int:
    return _react_limits_cfg()[0]


def _react_limits_cfg() -> tuple[int, int]:
    """(max_steps, timeout_sec) — 设置页优先，环境变量可覆盖步数。"""
    steps = 12
    timeout = 300
    try:
        from backend.plugins.agent_orchestrator.llm_client import ag_settings_public

        pub = ag_settings_public()
        steps = int(pub.get("react_max_steps") or steps)
        timeout = int(pub.get("react_timeout_sec") or timeout)
    except Exception:  # noqa: BLE001
        pass
    try:
        steps = max(1, min(24, int(os.environ.get("AGENT_REACT_MAX_STEPS") or steps)))
    except ValueError:
        steps = max(1, min(24, steps))
    timeout = max(60, min(1800, timeout))
    return steps, timeout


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

    # 每一轮用户发言重置步数预算，避免上一话题把 max_steps 用尽后只能误贴旧寒暄
    loop["iterations"] = 0
    loop["interrupted"] = False
    loop["stop_requested"] = False

    # 追加 human 消息到 LangGraph 会话（先补齐残缺 tool 对，再接用户话）
    msgs = sanitize_messages_for_llm(list(_MSG_STORE.get(run_id) or []))
    if not msgs:
        msgs = [human(run.get("message") or "")]

    if isinstance(pending, dict):
        # 写确认不应走 reply；走 confirm API。若误用 reply 提示
        if pending.get("kind") == "needs_confirmation":
            raise RuntimeError("写操作请使用确认写入，而不是普通回复")

        traj = loop.setdefault("trajectory", [])
        if traj and isinstance(traj[-1], dict):
            last = traj[-1]
            if str(last.get("observation") or "").startswith("awaiting_user"):
                last["observation"] = f"user_reply: {text[:500]}"

        prev_q = str(pending.get("question") or "").strip()
        wrapped = (
            f"【用户回答】{text}\n"
            "请据此继续完成原任务（调用合适工具或给出下一步），"
            "不要重新寒暄开场，也不要当成全新会话。"
        )
        if prev_q:
            wrapped = f"【你刚才向用户提出的问题】{prev_q[:400]}\n{wrapped}"
        msgs.append(human(wrapped))
        loop["pending"] = None
    else:
        msgs.append(human(text))

    _MSG_STORE[run_id] = msgs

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
