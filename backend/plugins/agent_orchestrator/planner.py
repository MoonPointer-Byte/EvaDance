"""规划器：规则 Mock + 运行态；LLM 规划见 llm_planner.build_plan。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from backend.plugins.agent_orchestrator.store import (
    delete_run_files,
    hydrate_runs,
    is_hydrated,
    persist_run,
)
from backend.plugins.agent_orchestrator.tools_catalog import get_tool, list_tools

# 内存运行态（启动后从磁盘 hydrate）
_RUNS: dict[str, dict[str, Any]] = {}


def _ensure_hydrated() -> None:
    if not is_hydrated():
        hydrate_runs(_RUNS)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_step(tool: str, title: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    meta = get_tool(tool) or {}
    name = tool or ""
    plugin = str(meta.get("plugin") or "")
    if (
        name.startswith("assignment.")
        or name.startswith("native_allocation.")
        or name.startswith("auto_push.")
        or plugin.startswith("automation_")
    ):
        kind, kind_label = "automation", "自动化流程"
    elif (
        name.startswith("tools.")
        or name.startswith("data_analysis.")
        or name.startswith("csv_viewer.")
        or name.startswith("subtitle_extract.")
        or plugin.startswith("tools_")
    ):
        kind, kind_label = "tools", "数据工具"
    elif name.startswith("resources.") or plugin in ("agent_orchestrator", "platform"):
        kind, kind_label = "resources", "平台资源"
    else:
        kind, kind_label = "other", "其它能力"
    return {
        "id": str(uuid.uuid4())[:8],
        "tool": tool,
        "title": title,
        "args": args or {},
        "risk": meta.get("risk", "read"),
        "status": "planned",
        "result": None,
        "error": None,
        "plugin": meta.get("plugin"),
        "description": meta.get("description"),
        "kind": kind,
        "kind_label": kind_label,
    }


# 兼容旧名
_step = make_step


def mock_plan(message: str) -> dict[str, Any]:
    """关键词规则规划（不调用外部模型）。"""
    text = (message or "").strip()
    steps: list[dict[str, Any]] = []

    if any(k in text for k in ("资源", "历史", "会话", "上次", "最近一次", "文件")):
        steps.append(make_step("resources.automation_sessions", "查看自动化分配历史资源"))
    if any(k in text for k in ("BI", "bi", "仪表盘", "抓取报表", "抓取 BI", "抓BI")):
        steps.append(make_step("tools.bi_scrape", "抓取 BI 报表数据"))
    if any(k in text for k in ("同步飞书", "飞书同步", "抓取飞书", "飞书抓取", "同步表", "多维表格同步")):
        steps.append(make_step("tools.feishu_scrape", "同步飞书多维表格"))
    if any(k in text for k in ("分配", "优化师", "分析", "权重", "占比", "体检")):
        steps.append(
            make_step(
                "assignment.analyze",
                "运行优化师分配分析（不写飞书）",
                {"strategy": "revenue_share" if "组" in text else "optimizer_weight"},
            )
        )
    if any(k in text for k in ("预览", "preview", "将写入")):
        steps.append(make_step("assignment.preview_write", "预览写回飞书内容"))
    want_write = any(k in text for k in ("写回", "写入飞书", "确认写入", "apply")) and not any(
        k in text for k in ("不要写", "不写飞书", "别写飞书", "先分析")
    )
    if want_write:
        if not any(s.get("tool") == "assignment.analyze" for s in steps):
            steps.append(
                make_step(
                    "assignment.analyze",
                    "运行优化师分配分析（写回前置）",
                    {"strategy": "revenue_share" if "组" in text else "optimizer_weight"},
                )
            )
        if not any(s.get("tool") == "assignment.preview_write" for s in steps):
            steps.append(make_step("assignment.preview_write", "预览写回飞书内容"))
        steps.append(make_step("assignment.apply", "写回飞书（需确认）"))

    if not steps:
        steps = [
            make_step("resources.automation_sessions", "查看现有自动化资源"),
            make_step("resources.tools_files", "查看工具落盘文件"),
        ]

    needs_confirmation = any(s.get("risk") in ("write", "destructive") for s in steps)
    return {
        "goal": text or "探索平台可用资源",
        "summary": f"已规划 {len(steps)} 步"
        + ("；含写操作，执行前需确认" if needs_confirmation else "（均为只读或可安全预览）"),
        "needs_confirmation": needs_confirmation,
        "steps": steps,
        "available_tools": [t["name"] for t in list_tools()],
        "planner": "mock_rules",
    }


def create_run(
    message: str,
    plan: dict[str, Any] | None = None,
    *,
    mode: str = "react",
) -> dict[str, Any]:
    _ensure_hydrated()
    if mode != "react":
        # 兼容旧调用：仍落到统一 react 壳，由上层决定是否 loop
        mode = "react"
    plan = plan or {
        "goal": (message or "").strip() or "平台任务",
        "summary": "准备进入统一 Agent 循环",
        "needs_confirmation": False,
        "steps": [],
        "planner": "react",
        "available_tools": [t["name"] for t in list_tools()],
    }
    note = "将根据意图：追问 / 只出计划 / 直接执行；写飞书仍需确认。"

    run_id = str(uuid.uuid4())
    run = {
        "id": run_id,
        "message": message,
        "mode": "react",
        "status": "planned",
        "created_at": _now(),
        "updated_at": _now(),
        "plan": plan,
        "execution_note": note,
        "context": {},
        "audit_path": None,
        "loop": {
            "max_steps": 12,
            "iterations": 0,
            "interrupted": False,
            "stop_requested": False,
            "trajectory": [],
            "final_answer": None,
            "started_at": None,
            "conversation": [],
            "pending": None,
        },
    }
    _RUNS[run_id] = run
    persist_run(run, event="plan")
    return run


def get_run(run_id: str) -> dict[str, Any] | None:
    _ensure_hydrated()
    run = _RUNS.get(run_id)
    if run:
        _restore_messages_if_needed(run_id)
        try:
            from backend.plugins.agent_orchestrator.lg_runner import recover_stale_running

            recover_stale_running(run)
        except Exception:  # noqa: BLE001
            pass
        return run
    # 再尝试 MySQL / 磁盘
    hydrate_runs(_RUNS)
    run = _RUNS.get(run_id)
    if run:
        _restore_messages_if_needed(run_id)
        try:
            from backend.plugins.agent_orchestrator.lg_runner import recover_stale_running

            recover_stale_running(run)
        except Exception:  # noqa: BLE001
            pass
    return run


def _restore_messages_if_needed(run_id: str) -> None:
    try:
        from backend.plugins.agent_orchestrator.lg_runner import _MSG_STORE
        from backend.plugins.agent_orchestrator.message_codec import loads_messages
        from backend.services.platform_store import load_agent_run

        if _MSG_STORE.get(run_id):
            return
        row = load_agent_run(run_id)
        if not row:
            return
        msgs = loads_messages(row.get("_messages"))
        if msgs:
            _MSG_STORE[run_id] = msgs
    except Exception:  # noqa: BLE001
        pass


def touch_run(run: dict[str, Any]) -> None:
    run["updated_at"] = _now()


def list_runs(limit: int = 50) -> list[dict[str, Any]]:
    _ensure_hydrated()
    items = sorted(
        _RUNS.values(),
        key=lambda r: r.get("updated_at") or r.get("created_at") or "",
        reverse=True,
    )
    # 列表也顺带解开明显卡死的 running，避免侧栏状态永远「执行中」
    try:
        from backend.plugins.agent_orchestrator.lg_runner import recover_stale_running

        for r in items:
            if r.get("status") == "running":
                recover_stale_running(r)
    except Exception:  # noqa: BLE001
        pass
    return items[:limit]


def delete_run(run_id: str) -> bool:
    _ensure_hydrated()
    existed = run_id in _RUNS
    _RUNS.pop(run_id, None)
    try:
        from backend.plugins.agent_orchestrator.lg_runner import clear_msg_store

        clear_msg_store(run_id)
    except Exception:  # noqa: BLE001
        pass
    deleted = delete_run_files(run_id)
    return existed or deleted


def public_run(run: dict[str, Any]) -> dict[str, Any]:
    """API 响应去掉内存私有字段。"""
    return {k: v for k, v in run.items() if not str(k).startswith("_")}
