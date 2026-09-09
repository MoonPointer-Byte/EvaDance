"""Edit Plan：校验 Agent 排片方案并转为 highlights。"""

from __future__ import annotations

import json
import re
from typing import Any

from backend.plugins.automation_promo_highlight.analyzer import fit_highlights_to_target, soft_duration_budget


def parse_plan_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        raise RuntimeError("空的 Edit Plan")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if not m:
            raise RuntimeError("无法解析 Edit Plan JSON") from None
        data = json.loads(m.group(0))
    if not isinstance(data, dict):
        raise RuntimeError("Edit Plan 必须是对象")
    return data


def apply_edit_plan(
    plan: dict[str, Any],
    *,
    duration: float,
    target_duration: float,
    candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """校验 Plan → highlights；优先贴近候选池。"""
    dur = max(0.5, float(duration or 1))
    target = max(8.0, float(target_duration or 30))
    soft = soft_duration_budget(target)
    clips_in = plan.get("clips") if isinstance(plan.get("clips"), list) else []
    if not clips_in:
        raise RuntimeError("Edit Plan 缺少 clips")

    pool = []
    for c in candidates or []:
        if isinstance(c, dict):
            pool.append((float(c.get("start") or 0), float(c.get("end") or 0), float(c.get("score") or 0)))

    highlights: list[dict[str, Any]] = []
    for item in clips_in:
        if not isinstance(item, dict):
            continue
        start = float(item.get("start") or 0)
        end = float(item.get("end") or 0)
        if end <= start:
            continue
        start = max(0.0, min(start, dur - 0.2))
        end = max(start + 0.2, min(end, dur))
        # 若声明 from=pool，吸附到最近候选
        from_pool = str(item.get("from") or "pool").lower() != "free"
        if from_pool and pool:
            best = min(pool, key=lambda p: abs(((p[0] + p[1]) / 2) - ((start + end) / 2)))
            if abs(((best[0] + best[1]) / 2) - ((start + end) / 2)) <= 4.0:
                start, end = best[0], best[1]
        role = str(item.get("role") or "clip")[:20]
        why = str(item.get("why") or "")[:80]
        highlights.append(
            {
                "start": round(start, 2),
                "end": round(end, 2),
                "score": float(item.get("score") or 0.8),
                "reason": f"Agent:{role}" + (f"·{why}" if why else ""),
                "caption": str(item.get("caption") or "")[:120],
                "role": role,
            }
        )

    if not highlights:
        raise RuntimeError("Edit Plan 无有效片段")

    highlights = sorted(highlights, key=lambda s: float(s["start"]))
    # 去重叠：后者让路
    cleaned: list[dict[str, Any]] = []
    for seg in highlights:
        if cleaned and float(seg["start"]) < float(cleaned[-1]["end"]):
            seg = dict(seg)
            seg["start"] = float(cleaned[-1]["end"])
            if float(seg["end"]) - float(seg["start"]) < 0.8:
                continue
        cleaned.append(seg)
    fitted = fit_highlights_to_target(cleaned, target_sec=target)
    total = sum(float(s["end"]) - float(s["start"]) for s in fitted)
    title_text = str(plan.get("title_text") or "").strip()[:200]
    return {
        "ok": True,
        "goal": str(plan.get("goal") or "")[:200],
        "title_text": title_text,
        "caption_policy": str(plan.get("caption_policy") or "")[:40],
        "highlights": fitted,
        "packed_duration": round(total, 2),
        "soft_budget": soft,
    }


def suggest_plan_with_llm(brief: dict[str, Any]) -> dict[str, Any]:
    """用 Agent LLM 根据 Video Brief 生成 Edit Plan。"""
    from backend.plugins.agent_orchestrator.llm_client import chat_completion, llm_configured

    if not llm_configured():
        raise RuntimeError("未配置 Agent LLM（设置页中转站 Key 或 AGENT_LLM_API_KEY），无法 Agent 排片")

    system = (
        "你是短视频宣传片导演。根据 Video Brief 选择镜头组成成片。"
        "优先使用 candidates 里的起止时间；总时长接近 target_duration，可略少于 soft_budget。"
        "只输出 JSON 对象，不要 markdown。"
    )
    user = json.dumps(brief, ensure_ascii=False)
    text = chat_completion(system=system, user=user, temperature=0.3, timeout=90.0)
    plan = parse_plan_json(text)
    applied = apply_edit_plan(
        plan,
        duration=float(brief.get("duration") or 0),
        target_duration=float(brief.get("target_duration") or 30),
        candidates=list(brief.get("candidates") or []),
    )
    applied["raw_plan"] = plan
    return applied
