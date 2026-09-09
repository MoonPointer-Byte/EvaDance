"""Agent HTTP API — LangGraph 统一助手（闲聊 / 干活 / 提需求）。"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.plugins.agent_orchestrator.audit import persist_run
from backend.plugins.agent_orchestrator.executor import cancel_writes, confirm_run, execute_run
from backend.plugins.agent_orchestrator.lg_graph import human
from backend.plugins.agent_orchestrator.lg_runner import _MSG_STORE
from backend.plugins.agent_orchestrator.llm_planner import planner_status
from backend.plugins.agent_orchestrator.planner import (
    create_run,
    delete_run,
    get_run,
    list_runs,
    public_run,
)
from backend.plugins.agent_orchestrator.react_loop import (
    continue_chat,
    reply_to_run,
    request_stop,
    run_react_loop,
)
from backend.plugins.agent_orchestrator.tools_catalog import list_tools
from backend.plugins.registry import collect_agent_tools
from backend.plugins.agent_orchestrator.llm_client import (
    ag_settings_public,
    list_provider_models,
    update_ag_settings,
)

router = APIRouter()


class AgSettingsRequest(BaseModel):
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key: str | None = None
    react_max_steps: int | None = None
    react_timeout_sec: int | None = None


class AgModelsBody(BaseModel):
    llm_base_url: str | None = None
    llm_api_key: str | None = None


class PlanRequest(BaseModel):
    message: str = Field(..., min_length=1, description="用户问题或任务描述")
    mode: Literal["react", "plan"] = Field(
        default="react",
        description="统一 Agent（LangGraph）；plan 仅为兼容字段",
    )
    auto_start: bool = Field(default=True, description="是否立即开始")
    run_id: str | None = Field(
        default=None,
        description="若提供则在同会话继续，而不是新建",
    )


class PlanResponse(BaseModel):
    run: dict[str, Any]


class ConfirmRequest(BaseModel):
    step_ids: list[str] | None = Field(
        default=None,
        description="要确认的步骤 id；为空则确认全部 awaiting_confirmation",
    )
    resume_loop: bool = Field(default=True, description="确认后继续循环")


class CancelRequest(BaseModel):
    step_ids: list[str] | None = Field(
        default=None,
        description="要取消的步骤 id；为空则取消全部 awaiting_confirmation",
    )


class LoopRequest(BaseModel):
    resume: bool = False
    max_steps: int | None = Field(default=None, ge=1, le=24)


class ReplyRequest(BaseModel):
    message: str = Field(..., min_length=1, description="追问回复，或同会话继续")


@router.get("/tools")
def agent_tools():
    items = list_tools()
    return {
        "items": items,
        "plugins": sorted({t.get("plugin") for t in items if t.get("plugin")}),
        "note": "LangGraph Agent：平台工具 + ask_user + propose_requirement",
    }


@router.get("/status")
def agent_status():
    status = planner_status()
    status["tool_count"] = len(list_tools())
    status["agent_tool_plugins"] = sorted(
        {t.get("plugin") for t in collect_agent_tools() if t.get("plugin")}
    )
    status["modes"] = ["react"]
    status["engine"] = "langgraph"
    status["actions"] = [
        "chat",
        "call_tool",
        "ask_user",
        "propose_requirement",
        "finish",
    ]
    status["settings"] = ag_settings_public()
    return status


@router.get("/settings")
def get_agent_settings():
    return {"ok": True, **ag_settings_public()}


@router.post("/settings/models")
def agent_list_models(body: AgModelsBody = AgModelsBody()):
    """从中转站拉取可用模型列表，供设置页自选。"""
    try:
        return list_provider_models(base_url=body.llm_base_url, api_key=body.llm_api_key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/settings")
def patch_agent_settings(body: AgSettingsRequest):
    try:
        item = update_ag_settings(
            llm_base_url=body.llm_base_url,
            llm_model=body.llm_model,
            llm_api_key=body.llm_api_key,
            react_max_steps=body.react_max_steps,
            react_timeout_sec=body.react_timeout_sec,
        )
        return {"ok": True, **item}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/plan", response_model=PlanResponse)
def agent_plan(req: PlanRequest):
    """新建会话，或 run_id 同线程继续。"""
    if req.run_id:
        try:
            run = continue_chat(req.run_id, req.message)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not run:
            raise HTTPException(status_code=404, detail="run 不存在")
        return {"run": public_run(run)}

    run = create_run(req.message, mode="react")
    if req.auto_start:
        run = run_react_loop(run["id"]) or run
    return {"run": public_run(run)}


@router.get("/runs")
def agent_runs(limit: int = 50):
    return {"items": [public_run(r) for r in list_runs(limit=limit)]}


@router.get("/runs/{run_id}")
def agent_run(run_id: str):
    run = get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run 不存在")
    return public_run(run)


@router.delete("/runs/{run_id}")
def agent_delete_run(run_id: str):
    if not delete_run(run_id):
        raise HTTPException(status_code=404, detail="run 不存在")
    return {"ok": True, "id": run_id}


@router.post("/runs/{run_id}/execute")
def agent_execute(run_id: str):
    run = execute_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run 不存在")
    return public_run(run)


@router.post("/runs/{run_id}/loop")
def agent_loop(run_id: str, body: LoopRequest | None = None):
    run = get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run 不存在")
    if body and body.max_steps:
        loop = run.setdefault("loop", {})
        loop["max_steps"] = body.max_steps
    out = run_react_loop(run_id, resume=bool(body.resume) if body else False)
    if not out:
        raise HTTPException(status_code=404, detail="run 不存在")
    return public_run(out)


@router.post("/runs/{run_id}/reply")
def agent_reply(run_id: str, body: ReplyRequest):
    try:
        run = reply_to_run(run_id, body.message)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not run:
        raise HTTPException(status_code=404, detail="run 不存在")
    return public_run(run)


@router.post("/runs/{run_id}/message")
def agent_message(run_id: str, body: ReplyRequest):
    """同会话继续闲聊或派活。"""
    try:
        run = continue_chat(run_id, body.message)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not run:
        raise HTTPException(status_code=404, detail="run 不存在")
    return public_run(run)


@router.post("/runs/{run_id}/stop")
def agent_stop(run_id: str):
    run = request_stop(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run 不存在")
    return public_run(run)


def _patch_react_observation(run: dict[str, Any], observation: str) -> None:
    loop = run.get("loop")
    if not isinstance(loop, dict):
        return
    traj = loop.get("trajectory")
    if not isinstance(traj, list) or not traj:
        return
    last = traj[-1]
    if isinstance(last, dict) and str(last.get("observation") or "").startswith("paused:"):
        last["observation"] = observation


@router.post("/runs/{run_id}/confirm")
def agent_confirm(run_id: str, body: ConfirmRequest | None = None):
    try:
        run = confirm_run(run_id, step_ids=(body.step_ids if body else None))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not run:
        raise HTTPException(status_code=404, detail="run 不存在")
    resume = True if body is None else bool(body.resume_loop)
    if run.get("mode") == "react":
        note = run.get("execution_note") or "写操作已确认"
        _patch_react_observation(run, f"confirmed: {note}")
        persist_run(run, event="react_confirm_obs")
        if resume and run.get("status") == "succeeded":
            msgs = list(_MSG_STORE.get(run_id) or [])
            msgs.append(human(f"用户已确认写操作并执行成功。说明：{note}。请继续或给出结论。"))
            _MSG_STORE[run_id] = msgs
            run = run_react_loop(run_id, resume=True) or run
    return public_run(run)


@router.post("/runs/{run_id}/cancel")
def agent_cancel(run_id: str, body: CancelRequest | None = None):
    try:
        run = cancel_writes(run_id, step_ids=(body.step_ids if body else None))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not run:
        raise HTTPException(status_code=404, detail="run 不存在")
    if run.get("mode") == "react":
        note = run.get("execution_note") or "写操作已取消"
        _patch_react_observation(run, f"cancelled: {note}")
        persist_run(run, event="react_cancel_obs")
    return public_run(run)
