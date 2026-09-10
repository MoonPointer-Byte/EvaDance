"""LangGraph 工具：平台白名单 + 追问 + 能力需求提案。"""

from __future__ import annotations

import json
from typing import Any, Callable

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from backend.plugins.agent_orchestrator.executor import invoke_tool
from backend.plugins.agent_orchestrator.tools_catalog import get_tool, list_tools, requires_write_confirmation


def tool_to_lc_name(name: str) -> str:
    return (name or "").replace(".", "__")


def lc_name_to_tool(name: str) -> str:
    return (name or "").replace("__", ".")


class AskUserArgs(BaseModel):
    question: str = Field(..., description="向用户提出的问题，一次只问最关键的一点")
    options: list[str] = Field(default_factory=list, description="可选快捷回复，最多 4 条")


class ProposeRequirementArgs(BaseModel):
    title: str = Field(..., description="需求标题，简短明确")
    problem: str = Field(..., description="用户想达成什么、当前卡在哪里")
    proposed_capability: str = Field(
        ...,
        description="建议平台新增的能力/工具/自动化流程（需求描述，不是假装已有）",
    )
    acceptance_criteria: list[str] = Field(
        default_factory=list,
        description="验收标准条目，便于产品/研发理解",
    )
    related_existing: list[str] = Field(
        default_factory=list,
        description="相关的现有工具名（若有），便于对照缺口",
    )


def _control_payload(kind: str, **kwargs: Any) -> str:
    return json.dumps({"__control__": kind, **kwargs}, ensure_ascii=False)


def build_control_tools() -> list[StructuredTool]:
    def ask_user(question: str, options: list[str] | None = None) -> str:
        opts = [str(o).strip() for o in (options or []) if str(o).strip()][:4]
        return _control_payload("ask_user", question=question.strip(), options=opts)

    def propose_requirement(
        title: str,
        problem: str,
        proposed_capability: str,
        acceptance_criteria: list[str] | None = None,
        related_existing: list[str] | None = None,
    ) -> str:
        return _control_payload(
            "propose_requirement",
            title=title.strip(),
            problem=problem.strip(),
            proposed_capability=proposed_capability.strip(),
            acceptance_criteria=[str(x).strip() for x in (acceptance_criteria or []) if str(x).strip()][
                :8
            ],
            related_existing=[str(x).strip() for x in (related_existing or []) if str(x).strip()][:8],
        )

    return [
        StructuredTool.from_function(
            name="ask_user",
            description=(
                "需要用户补充信息、确认意图或做选择时必须调用本工具；"
                "严禁只用纯文本提问后结束本轮。一次只问一个关键问题；"
                "有明确选项时填 options（最多 4 条）。"
            ),
            func=ask_user,
            args_schema=AskUserArgs,
        ),
        StructuredTool.from_function(
            name="propose_requirement",
            description=(
                "当用户需求超出当前平台已注册工具/自动化/资源能力时调用："
                "用「需求文档」方式向用户说明缺口与建议能力，"
                "严禁假装调用不存在的工具或编造执行结果。"
            ),
            func=propose_requirement,
            args_schema=ProposeRequirementArgs,
        ),
    ]


def build_platform_tools(
    *,
    get_context: Callable[[], dict[str, Any]],
    on_step: Callable[[str, dict[str, Any], dict[str, Any]], None] | None = None,
) -> list[StructuredTool]:
    """把 tools_catalog 转为 LangChain StructuredTool；写工具会返回 needs_confirmation。"""
    tools: list[StructuredTool] = []

    for meta in list_tools():
        name = str(meta.get("name") or "")
        if not name:
            continue
        lc_name = tool_to_lc_name(name)
        desc = str(meta.get("description") or name)
        risk = meta.get("risk", "read")
        schema_props = ((meta.get("args_schema") or {}).get("properties") or {}) if isinstance(
            meta.get("args_schema"), dict
        ) else {}

        # 动态 args：用通用 dict，避免为每个工具 codegen
        def _make_runner(tool_name: str, tool_risk: str):
            def _run(**kwargs: Any) -> str:
                ctx = get_context()
                # 需确认的写工具：不自动执行；本地剪辑等可直接跑
                gated = requires_write_confirmation(tool_name, tool_risk)
                result = invoke_tool(
                    tool_name,
                    kwargs,
                    ctx,
                    allow_write=not gated,
                )
                if on_step:
                    on_step(tool_name, kwargs, result)
                if result.get("needs_confirmation"):
                    return _control_payload(
                        "needs_confirmation",
                        tool=tool_name,
                        args=kwargs,
                        summary=result.get("summary") or "写操作需确认",
                        result=result,
                    )
                return json.dumps(
                    {
                        "ok": result.get("ok", True),
                        "summary": result.get("summary") or result,
                        "tool": tool_name,
                    },
                    ensure_ascii=False,
                    default=str,
                )[:4000]

            _run.__name__ = lc_name
            _run.__doc__ = f"{desc}（risk={tool_risk}）"
            return _run

        runner = _make_runner(name, str(risk))

        from pydantic import create_model

        if not schema_props:
            ArgsModel = create_model(f"Args_{lc_name}")  # type: ignore[call-arg]
        else:
            field_defs: dict[str, Any] = {}
            for k, prop in schema_props.items():
                desc = str((prop or {}).get("description") or k) if isinstance(prop, dict) else k
                field_defs[k] = (Any, Field(default=None, description=desc))
            ArgsModel = create_model(f"Args_{lc_name}", **field_defs)  # type: ignore[call-arg]

        tools.append(
            StructuredTool.from_function(
                name=lc_name,
                description=f"[{risk}] {desc}",
                func=runner,
                args_schema=ArgsModel,
            )
        )

    return tools


def parse_control(content: str) -> dict[str, Any] | None:
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(data, dict) and data.get("__control__"):
        return data
    return None


def tool_meta_or_control(name: str) -> dict[str, Any]:
    if name in ("ask_user", "propose_requirement"):
        return {"name": name, "risk": "read", "plugin": "agent", "description": name}
    real = lc_name_to_tool(name)
    return get_tool(real) or {"name": real, "risk": "read"}
