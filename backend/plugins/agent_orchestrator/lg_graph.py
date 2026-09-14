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
2. 用户要办实事：只调用与当前任务直接相关的工具；禁止「先扫一遍资源目录」式乱调工具。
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

重要：
- 用户已回答你的追问后：必须接着原任务往下做（调用对应工具或给出可执行下一步），禁止重新「你好 / 又见面了」式开场。
- 视频剪辑 / 宣发短片 / 截取 N 秒：只能用 video_edit.*，禁止调用 resources.*、assignment.*、data_analysis.*、automation 类工具。
- 若用户消息含「【用户已上传素材】」与 asset_id：
  1) video_edit.create_project：画布宽高优先用素材里的 suggest_width/suggest_height（或 width×height）；
     横屏素材用横屏画布（如 1920x1080），竖屏用竖屏（如 1080x1920），方屏用方屏。
     禁止在用户未要求「竖屏/9:16/抖音比例」时强行 1080x1920。
     仅当用户明确要改比例时才用其它尺寸。
  2) video_edit.set_timeline：video_track 使用上传的 asset_id；in/out 为素材内时间（秒）；
     可同时传入 width/height 与工程一致。
  3) video_edit.render，再用 get_job 跟进（如需）
  禁止再索要本机路径；禁止只空谈不做。
- 用户要「亮点 / 精彩 / 宣发」但未指定起止时间：不要声称「完全没法做」；先按合理默认切一段并说明取值
  （例如片头 0~N 秒，或片中 duration/2 起切 N 秒），执行上述三步；若用户事后要改区间再调 set_timeline + render。
- 保留原声：video_track 片段自带音轨即可，audio_track 必须留空 []。
  禁止把同一视频 asset_id 再写进 audio_track（会与原声叠混，开头出现电音/啸叫）。
  仅当用户要另加 BGM/配乐时才往 audio_track 放独立音频素材，且 volume 建议 0.15~0.35，loop 默认 true。
  可用 video_edit.list_stock_bgm 取内置配乐 asset_id（stock_warm / stock_upbeat 等）。
  不要字幕则 text_track=[]。
- 片段过渡：每段可写开头 transition+transition_dur，以及结尾 outro+outro_dur（如 fade/wipeleft/slideleft，0.4~0.8 秒）；
  接缝优先用上一段 outro，否则用下一段 transition；首段可用 fadeblack 开场，末段可用 fadeblack 收尾。
  用户未提过渡时可默认段间 fade 0.5s，硬切则省略。
- 高光/精彩前置再接正文：必须在 video_track 里按播放顺序写多段 clip（每段都有 in/out），
  每一段都会保留该区间原声；禁止只渲染高光、或把后段做成无音轨片段。
  同素材多段剪切时仍全部放入 video_track，不要用 audio_track 去「补」后段声音。
- 渲染开始或完成后：回复里必须写出「渲染任务：`{job_id}`」，并附上预览路径
  `/api/tools/video-edit/jobs/{job_id}/file`，方便界面直接播放成片。
- 对用户回复禁止写出本机绝对路径（如 /Volumes/...、/Users/...、C:\\...）；
  不要写「本地文件」字段；规格用「分辨率 · fps · 是否原声/字幕」即可；分镜顺序可简述段数与总时长。
"""


class GraphState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    pause: NotRequired[dict[str, Any] | None]
    iterations: NotRequired[int]


def _react_limits() -> tuple[int, int]:
    """返回 (max_steps, llm_timeout_sec)，优先读 ag_settings，再回退环境变量。"""
    steps = 12
    timeout = 90
    try:
        from backend.plugins.agent_orchestrator.llm_client import ag_settings_public

        pub = ag_settings_public()
        steps = int(pub.get("react_max_steps") or steps)
        # 单次 LLM 调用超时：总超时的一部分，夹在 30–180s
        total = int(pub.get("react_timeout_sec") or 300)
        timeout = max(30, min(180, total // 3 if total >= 90 else 90))
    except Exception:  # noqa: BLE001
        pass
    try:
        steps = max(1, min(24, int(os.environ.get("AGENT_REACT_MAX_STEPS") or steps)))
    except ValueError:
        steps = max(1, min(24, steps))
    return steps, timeout


def _max_steps() -> int:
    return _react_limits()[0]


def _build_llm(*, timeout: int | None = None):
    cfg = llm_settings()
    if not cfg["api_key"]:
        raise RuntimeError("未配置 Agent LLM API Key（设置页或 AGENT_LLM_API_KEY）")
    _, default_timeout = _react_limits()
    return ChatOpenAI(
        model=cfg["model"],
        api_key=cfg["api_key"],
        base_url=cfg["base_url"],
        temperature=0.35,
        timeout=timeout if timeout is not None else default_timeout,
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


def build_graph(
    *,
    get_context,
    on_platform_step=None,
    should_stop=None,
    max_steps: int | None = None,
    llm_timeout: int | None = None,
    on_progress=None,
):
    """编译 LangGraph。get_context() 返回可变 context dict。

    should_stop: 可选回调，返回 True 时在 agent/tools 节点边界打断（Harness 式 Stop）。
    on_progress: 可选回调 (phase, detail) 便于前端轮询看到进度。
    """
    control = build_control_tools()
    platform = build_platform_tools(get_context=get_context, on_step=on_platform_step)
    tools = control + platform
    tools_by_name = {t.name: t for t in tools}
    step_limit = max(1, min(24, int(max_steps) if max_steps is not None else _max_steps()))
    llm = _build_llm(timeout=llm_timeout).bind_tools(tools)

    def _stopped() -> bool:
        try:
            return bool(should_stop and should_stop())
        except Exception:  # noqa: BLE001
            return False

    def agent_node(state: GraphState) -> dict[str, Any]:
        if _stopped():
            return {"pause": {"kind": "interrupted", "reason": "stop_requested"}}
        if on_progress:
            try:
                on_progress("thinking", f"推理中 · 第 {int(state.get('iterations') or 0) + 1} 步")
            except Exception:  # noqa: BLE001
                pass
        msgs = sanitize_messages_for_llm(list(state.get("messages") or []))
        # 每轮带上工具目录，避免模型遗忘
        sys_text = SYSTEM_PROMPT + "\n\n" + _tools_catalog_blurb()
        # 最近用户话里有上传素材时，再钉一条硬约束，减少乱调 resources.*
        recent_human = ""
        for m in reversed(msgs):
            if isinstance(m, HumanMessage):
                c = m.content
                recent_human = c if isinstance(c, str) else str(c or "")
                break
        if "【用户已上传素材】" in recent_human or "asset_id=" in recent_human:
            sys_text += (
                "\n\n【本轮硬约束】用户已提供上传素材 asset_id。"
                "本轮只能使用 video_edit.create_project / set_timeline / render"
                "（必要时 get_project / get_job）。"
                "create_project 的 width/height 必须用素材的 suggest_width×suggest_height（或原片 width×height），"
                "横屏勿改竖屏；仅当用户明确要求竖屏/9:16 时才用 1080x1920。"
                "禁止 resources.*、assignment.*、data_analysis.* 及任何自动化列表工具。"
                "若要截取短片且未给起止时间：先用默认区间（如 0~5 或片中 5 秒）完成剪辑并说明取值。"
            )
        sys = SystemMessage(content=sys_text)
        # 若已有 system，替换首条；否则插入
        if msgs and isinstance(msgs[0], SystemMessage):
            invoke_msgs = [sys, *msgs[1:]]
        else:
            invoke_msgs = [sys, *msgs]
        resp = llm.invoke(invoke_msgs)
        # 若已请求停止且模型要调工具：仍把 AIMessage 交给 tools 节点补齐占位后再打断
        return {"messages": [resp], "iterations": int(state.get("iterations") or 0) + 1}

    def tools_node(state: GraphState) -> dict[str, Any]:
        last = state["messages"][-1] if state.get("messages") else None
        if not isinstance(last, AIMessage) or not last.tool_calls:
            if _stopped():
                return {"pause": {"kind": "interrupted", "reason": "stop_requested"}}
            return {"pause": None}

        out_messages: list[AnyMessage] = []
        pause: dict[str, Any] | None = None

        if _stopped():
            for pending_call in last.tool_calls:
                cid = pending_call.get("id") or pending_call.get("name") or "tool"
                out_messages.append(
                    ToolMessage(
                        content=json.dumps(
                            {
                                "ok": False,
                                "error": "interrupted",
                                "summary": "用户已停止，工具未执行",
                            },
                            ensure_ascii=False,
                        ),
                        tool_call_id=cid,
                        name=pending_call.get("name") or "tool",
                    )
                )
            return {
                "messages": out_messages,
                "pause": {"kind": "interrupted", "reason": "stop_requested"},
            }

        for call in last.tool_calls:
            if _stopped():
                pause = {"kind": "interrupted", "reason": "stop_requested"}
                # 为尚未执行的 tool_calls 补占位，避免下一轮 400
                done_ids = {getattr(m, "tool_call_id", None) for m in out_messages}
                for pending_call in last.tool_calls:
                    cid = pending_call.get("id") or pending_call.get("name")
                    if cid in done_ids:
                        continue
                    out_messages.append(
                        ToolMessage(
                            content=json.dumps(
                                {
                                    "ok": False,
                                    "error": "interrupted",
                                    "summary": "用户已停止，工具未执行",
                                },
                                ensure_ascii=False,
                            ),
                            tool_call_id=cid,
                            name=pending_call.get("name") or "tool",
                        )
                    )
                break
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
            if on_progress:
                try:
                    on_progress("tool", f"调用 · {name}")
                except Exception:  # noqa: BLE001
                    pass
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
        if state.get("pause"):
            return "end"
        if int(state.get("iterations") or 0) >= step_limit:
            return "end"
        return "end"

    def route_after_tools(state: GraphState) -> Literal["agent", "end"]:
        if state.get("pause"):
            return "end"
        if int(state.get("iterations") or 0) >= step_limit:
            return "end"
        return "agent"

    g = StateGraph(GraphState)
    g.add_node("agent", agent_node)
    g.add_node("tools", tools_node)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route_after_agent, {"tools": "tools", "end": END})
    g.add_conditional_edges("tools", route_after_tools, {"agent": "agent", "end": END})
    return g.compile()


def _ai_message_text(m: AIMessage) -> str | None:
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


def last_ai_text(messages: list[AnyMessage]) -> str | None:
    for m in reversed(messages or []):
        if isinstance(m, AIMessage) and not m.tool_calls:
            got = _ai_message_text(m)
            if got:
                return got
    return None


def last_ai_text_since_last_human(messages: list[AnyMessage]) -> str | None:
    """只取「最近一条用户消息之后」的助手正文，避免把更早寒暄当成新回复。"""
    msgs = list(messages or [])
    start = 0
    for i in range(len(msgs) - 1, -1, -1):
        if isinstance(msgs[i], HumanMessage):
            start = i + 1
            break
    for m in reversed(msgs[start:]):
        if isinstance(m, AIMessage) and not m.tool_calls:
            got = _ai_message_text(m)
            if got:
                return got
    return None


def human(content: str) -> HumanMessage:
    return HumanMessage(content=content)
