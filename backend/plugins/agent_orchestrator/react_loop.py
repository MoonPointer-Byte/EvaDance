"""兼容层：ReAct API 现由 LangGraph Runner 实现。"""

from __future__ import annotations

from backend.plugins.agent_orchestrator.lg_runner import (  # noqa: F401
    continue_chat,
    reply_to_run,
    request_stop,
    run_react_loop,
)
