"""智能通读：时间轴采样 → 视觉打分 → 连贯排片（宣传片优先连续性）。"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path
from typing import Any

from backend.plugins.automation_promo_highlight.analyzer import (
    compact_reason,
    fit_highlights_to_target,
    soft_duration_budget,
)
from backend.plugins.automation_promo_highlight.plan import apply_edit_plan, parse_plan_json
from backend.plugins.automation_promo_highlight.vision import (
    extract_jpeg_at,
    score_frame,
    vision_available,
)

logger = logging.getLogger(__name__)

DEFAULT_INTERVAL = 3.0
MAX_SAMPLES = 36
# 成段门槛略低，方便把相邻中高分连成连续块
KEEP_SCORE = 5
GAP_MERGE_SEC = 6.0  # 采样点间隔小于此视为同一叙事块
MIN_BLOCK_SEC = 5.0
MAX_BLOCK_SEC = 18.0
MAX_CLIPS = 3  # 宣传片宁少勿碎

READTHROUGH_SCORE_PROMPT = (
    "你在为「一条可连续观看的宣传片」选素材，不是挑零散封面。"
    "根据这一帧判断：主体是否清晰、是否有情节/动作推进、是否适合放进成片中段（而非黑场/过场/空镜/模糊）。"
    "高分：人物/产品清楚、情绪或动作在发生、画面信息量大。"
    "低分：过场、空镜、背面走路、字幕板、严重晃动、与前后难衔接的孤立画面。"
    "只输出 JSON：{\"score\":1到10的整数,\"reason\":\"不超过16字中文\"}"
)


def build_sample_times(
    duration: float,
    scene_cuts: list[float] | None = None,
    *,
    interval: float = DEFAULT_INTERVAL,
    max_samples: int = MAX_SAMPLES,
) -> list[float]:
    """切镜后起幅 + 较密均匀采样，利于连成连续块。"""
    dur = max(0.5, float(duration or 0))
    pts: list[float] = []

    for t in (0.5, dur * 0.33, dur * 0.66, max(0.5, dur - 0.8)):
        if 0.2 <= t < dur - 0.15:
            pts.append(round(t, 2))

    cuts = [float(t) for t in (scene_cuts or []) if 0.2 < float(t) < dur - 0.2]
    for t in cuts:
        pts.append(round(min(dur - 0.2, t + 0.4), 2))

    step = max(2.0, float(interval or DEFAULT_INTERVAL))
    t = step * 0.5
    while t < dur - 0.3:
        pts.append(round(t, 2))
        t += step

    pts = sorted(set(pts))
    merged: list[float] = []
    for p in pts:
        if not merged or p - merged[-1] >= 0.9:
            merged.append(p)
    if len(merged) <= max_samples:
        return merged

    keep = {0, len(merged) - 1}
    inner = max_samples - 2
    for i in range(max(0, inner)):
        if inner > 1:
            idx = 1 + int(round(i * (len(merged) - 3) / max(1, inner - 1)))
        else:
            idx = len(merged) // 2
        keep.add(max(1, min(len(merged) - 2, idx)))
    return [merged[i] for i in sorted(keep)]


def _cluster_contiguous_blocks(
    samples: list[dict[str, Any]],
    *,
    duration: float,
    keep_score: int = KEEP_SCORE,
) -> list[dict[str, Any]]:
    """把相邻高分采样点连成连续时间块（宣传片连贯性核心）。"""
    dur = max(0.5, float(duration))
    ok = sorted(
        [s for s in samples if s.get("ok") and int(s.get("vision_score") or 0) >= keep_score],
        key=lambda s: float(s.get("t") or 0),
    )
    if not ok:
        ok = sorted(
            [s for s in samples if s.get("ok") and int(s.get("vision_score") or 0) >= 3],
            key=lambda s: float(s.get("t") or 0),
        )

    blocks: list[dict[str, Any]] = []
    cur: list[dict[str, Any]] = []
    for s in ok:
        if not cur:
            cur = [s]
            continue
        prev_t = float(cur[-1].get("t") or 0)
        t = float(s.get("t") or 0)
        if t - prev_t <= GAP_MERGE_SEC:
            cur.append(s)
        else:
            blocks.append(_finalize_block(cur, duration=dur))
            cur = [s]
    if cur:
        blocks.append(_finalize_block(cur, duration=dur))

    # 过滤过短块；过长则保留中心
    out: list[dict[str, Any]] = []
    for b in blocks:
        if not b:
            continue
        span = float(b["end"]) - float(b["start"])
        if span < MIN_BLOCK_SEC * 0.7 and len(blocks) > 1:
            continue
        out.append(b)
    return out or [b for b in blocks if b]


def _finalize_block(points: list[dict[str, Any]], *, duration: float) -> dict[str, Any]:
    dur = max(0.5, float(duration))
    ts = [float(p.get("t") or 0) for p in points]
    scores = [int(p.get("vision_score") or 0) for p in points]
    t0, t1 = min(ts), max(ts)
    # 向两侧各扩一点，形成可看的连续段
    pad = 1.6
    start = max(0.0, t0 - pad)
    end = min(dur, t1 + pad)
    span = end - start
    if span < MIN_BLOCK_SEC:
        mid = (start + end) / 2
        start = max(0.0, mid - MIN_BLOCK_SEC / 2)
        end = min(dur, start + MIN_BLOCK_SEC)
        if end - start < MIN_BLOCK_SEC:
            start = max(0.0, end - MIN_BLOCK_SEC)
    elif span > MAX_BLOCK_SEC:
        # 取块内最高分附近的窗口
        best_i = max(range(len(points)), key=lambda i: scores[i])
        mid = ts[best_i]
        start = max(0.0, mid - MAX_BLOCK_SEC / 2)
        end = min(dur, start + MAX_BLOCK_SEC)
        if end - start < MAX_BLOCK_SEC:
            start = max(0.0, end - MAX_BLOCK_SEC)

    avg = sum(scores) / max(1, len(scores))
    peak = max(scores) if scores else 0
    notes = [str(p.get("reason") or "") for p in points if p.get("reason")]
    note = notes[len(notes) // 2] if notes else ""
    # 连续采样点越多，越像完整叙事段（压制孤立高分帧）
    cohesion = min(1.0, len(points) / 4.0)
    span = max(0.1, end - start)
    score = 0.35 + avg * 0.1 + peak * 0.05 + cohesion * 0.35 + min(0.25, span / 40.0)
    return {
        "start": round(start, 2),
        "end": round(end, 2),
        "score": round(score, 3),
        "reason": compact_reason(f"连贯段均{avg:.0f}/峰{peak}", note),
        "caption": "",
        "vision_score": peak,
        "vision_reason": note[:40],
        "role": "block",
        "sample_count": len(points),
    }


def pack_contiguous_promo(
    blocks: list[dict[str, Any]],
    *,
    target_sec: float,
    source_duration: float,
) -> list[dict[str, Any]]:
    """围绕最强连续块扩展，优先单段/邻段，避免远距离跳切拼盘。"""
    target = max(8.0, float(target_sec or 30))
    soft = soft_duration_budget(target)
    dur = max(0.5, float(source_duration))
    if not blocks:
        end = min(dur, target)
        return [{"start": 0.0, "end": round(end, 2), "score": 0.2, "reason": "通读兜底：片头连续段"}]

    ranked = sorted(blocks, key=lambda b: float(b.get("score") or 0), reverse=True)
    chrono = sorted(blocks, key=lambda b: float(b["start"]))

    def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
        return abs(float(a["start"]) - float(b["start"])) < 0.08 and abs(float(a["end"]) - float(b["end"])) < 0.08

    # 策略 A：单段已够长 → 只取这一段（最连贯）
    for b in ranked:
        span = float(b["end"]) - float(b["start"])
        if span >= min(target * 0.7, soft * 0.65):
            start = float(b["start"])
            end = min(float(b["end"]), start + soft)
            need = min(soft, max(target, span))
            if end - start < need:
                end = min(dur, start + need)
                if end > float(b["end"]) + 2.5:
                    # 略向后延一点仍算同段
                    end = min(dur, max(float(b["end"]), start + need))
            return [
                {
                    **b,
                    "start": round(start, 2),
                    "end": round(min(end, start + soft), 2),
                    "role": "feature",
                    "reason": compact_reason("单段连贯成片", str(b.get("reason") or "")),
                }
            ]

    anchor = ranked[0]
    anchor_i = next(i for i, b in enumerate(chrono) if _same(b, anchor))

    # 策略 B：只收「邻接」块（与当前选区 gap ≤ 8s），不够时长则拉长锚点块
    selected = [dict(chrono[anchor_i])]
    sel_start = float(selected[0]["start"])
    sel_end = float(selected[0]["end"])

    def total_span() -> float:
        return sel_end - sel_start if len(selected) == 1 else sum(
            float(x["end"]) - float(x["start"]) for x in selected
        )

    # 向两侧扩展邻接块
    changed = True
    while changed and total_span() < soft - 0.5 and len(selected) < MAX_CLIPS:
        changed = False
        # 右邻
        right_cand = None
        for b in chrono[anchor_i + 1 :]:
            if any(_same(b, s) for s in selected):
                continue
            gap = float(b["start"]) - sel_end
            if 0 <= gap <= 8.0 or (gap < 0 and float(b["end"]) > sel_end):
                right_cand = b
                break
            if gap > 8.0:
                break
        if right_cand is not None and total_span() < soft - 0.5:
            # 若几乎相连，合并成一段
            if float(right_cand["start"]) - sel_end <= 2.5 and len(selected) == 1:
                sel_end = max(sel_end, float(right_cand["end"]))
                selected[0] = {
                    **selected[0],
                    "end": round(sel_end, 2),
                    "score": max(float(selected[0].get("score") or 0), float(right_cand.get("score") or 0)),
                    "reason": compact_reason("邻段粘合", str(right_cand.get("reason") or "")),
                }
            else:
                selected.append(dict(right_cand))
                selected = sorted(selected, key=lambda x: float(x["start"]))
                sel_end = max(float(x["end"]) for x in selected)
                sel_start = min(float(x["start"]) for x in selected)
            changed = True
            continue
        # 左邻
        left_cand = None
        for b in reversed(chrono[:anchor_i]):
            if any(_same(b, s) for s in selected):
                continue
            gap = sel_start - float(b["end"])
            if 0 <= gap <= 8.0 or (gap < 0 and float(b["start"]) < sel_start):
                left_cand = b
                break
            if gap > 8.0:
                break
        if left_cand is not None and total_span() < soft - 0.5:
            if sel_start - float(left_cand["end"]) <= 2.5 and len(selected) == 1:
                sel_start = min(sel_start, float(left_cand["start"]))
                selected[0] = {
                    **selected[0],
                    "start": round(sel_start, 2),
                    "score": max(float(selected[0].get("score") or 0), float(left_cand.get("score") or 0)),
                    "reason": compact_reason("邻段粘合", str(left_cand.get("reason") or "")),
                }
            else:
                selected.append(dict(left_cand))
                selected = sorted(selected, key=lambda x: float(x["start"]))
                sel_end = max(float(x["end"]) for x in selected)
                sel_start = min(float(x["start"]) for x in selected)
            changed = True

    # 仍不够长：在锚点块上向两侧拉伸，保持单段连续
    if total_span() < target * 0.9:
        need = min(soft, target) - total_span()
        if len(selected) == 1 and need > 0.5:
            extra_l = need * 0.35
            extra_r = need - extra_l
            sel_start = max(0.0, float(selected[0]["start"]) - extra_l)
            sel_end = min(dur, float(selected[0]["end"]) + extra_r)
            if sel_end - sel_start > soft:
                sel_end = sel_start + soft
            selected[0] = {
                **selected[0],
                "start": round(sel_start, 2),
                "end": round(sel_end, 2),
                "role": "feature",
                "reason": compact_reason("单段拉长保连贯", str(selected[0].get("reason") or "")),
            }
        elif need > 0.5:
            # 多段时只拉最后一段，避免再引入远切
            last = selected[-1]
            ne = min(dur, float(last["end"]) + need, float(last["start"]) + MAX_BLOCK_SEC + 4)
            selected[-1] = {**last, "end": round(ne, 2)}

    selected = sorted(selected, key=lambda x: float(x["start"]))
    # 再次合并几乎相连的段
    merged: list[dict[str, Any]] = []
    for seg in selected:
        if merged and float(seg["start"]) - float(merged[-1]["end"]) <= 2.0:
            merged[-1] = {
                **merged[-1],
                "end": round(max(float(merged[-1]["end"]), float(seg["end"])), 2),
                "score": max(float(merged[-1].get("score") or 0), float(seg.get("score") or 0)),
                "reason": compact_reason("近切合并", str(seg.get("reason") or "")),
            }
        else:
            merged.append(dict(seg))

    if len(merged) == 1:
        merged[0]["role"] = "feature"
    else:
        merged[0]["role"] = "hook"
        merged[-1]["role"] = "ending"
        for p in merged[1:-1]:
            p["role"] = "build"
    return fit_highlights_to_target(merged, target_sec=target)



def _plan_with_text_llm(
    samples: list[dict[str, Any]],
    blocks: list[dict[str, Any]],
    *,
    duration: float,
    target_duration: float,
    user_brief: str = "",
) -> dict[str, Any] | None:
    """用文本 LLM 基于连续块做宣传片排片（强调连贯）。"""
    try:
        from backend.plugins.agent_orchestrator.llm_client import chat_completion, llm_configured

        if not llm_configured():
            return None
        soft = soft_duration_budget(target_duration)
        timeline = [
            {"t": s.get("t"), "score": s.get("vision_score"), "note": s.get("reason")}
            for s in samples
            if s.get("ok") and int(s.get("vision_score") or 0) >= 4
        ][:48]
        block_hint = [
            {
                "start": b.get("start"),
                "end": b.get("end"),
                "score": b.get("score"),
                "note": b.get("reason"),
            }
            for b in blocks[:12]
        ]
        if len(timeline) < 3 and len(block_hint) < 1:
            return None
        system = (
            "你是短视频宣传片剪辑导演。目标是做出「能一口气看完」的宣传片，不是高光拼盘。\n"
            "硬性规则：\n"
            "1) 时间必须升序；禁止前后乱跳。\n"
            "2) 优先选用「连续块」candidates，可微调边界，勿拆成碎切。\n"
            "3) 成片 2~4 段即可；单段尽量 4~12 秒；总时长接近目标，可略少于软上限。\n"
            "4) 相邻段叙事要能接上（同场景/同主体/情节推进）；跨度过大的跳切不要。\n"
            "5) 结构建议：hook → build → climax/ending；若一段已经够好，允许只出 1 段长镜头。\n"
            "只输出 JSON："
            '{"goal":"...","title_text":"...",'
            '"clips":[{"start":秒,"end":秒,"role":"hook|build|climax|ending","why":"短","score":0-1,"from":"free"}]}\n'
            f"目标 {target_duration}s，软上限 {soft:.1f}s，源片 0~{duration:.1f}s。"
        )
        user = json.dumps(
            {
                "user_brief": user_brief or "做成连贯可看的宣传短片",
                "duration": duration,
                "target_duration": target_duration,
                "soft_budget": soft,
                "contiguous_blocks": block_hint,
                "timeline": timeline,
            },
            ensure_ascii=False,
        )
        text = chat_completion(system=system, user=user, temperature=0.2, timeout=90.0)
        plan = parse_plan_json(text)
        # 后处理：强制升序、限制段数
        clips = plan.get("clips") if isinstance(plan.get("clips"), list) else []
        clips = [c for c in clips if isinstance(c, dict)][:MAX_CLIPS]
        clips = sorted(clips, key=lambda c: float(c.get("start") or 0))
        plan["clips"] = clips
        applied = apply_edit_plan(plan, duration=duration, target_duration=target_duration, candidates=blocks)
        # 连续性校验：跳切过大则放弃 LLM 方案
        hs = applied.get("highlights") or []
        for i in range(1, len(hs)):
            gap = float(hs[i]["start"]) - float(hs[i - 1]["end"])
            if gap > 18.0:
                logger.info("readthrough llm plan rejected: jump gap=%.1fs", gap)
                return None
        applied["raw_plan"] = plan
        applied["planner"] = "agent_llm_contiguous"
        return applied
    except Exception as exc:  # noqa: BLE001
        logger.warning("readthrough text plan skipped: %s", exc)
        return None


def run_readthrough(
    video_path: Path,
    *,
    duration: float,
    target_duration: float = 30.0,
    scene_cuts: list[float] | None = None,
    user_brief: str = "",
    interval: float = DEFAULT_INTERVAL,
    max_samples: int = MAX_SAMPLES,
) -> dict[str, Any]:
    """通读：采样打分 → 连成连续块 → LLM/规则连贯排片。"""
    info = vision_available()
    if not info.get("ok"):
        return {
            "ok": False,
            "error": info.get("error") or "视觉中转站未配置",
            "samples": [],
            "candidates": [],
            "highlights": [],
            "model": info.get("model"),
        }

    dur = max(0.5, float(duration or 0))
    target = max(8.0, float(target_duration or 30))
    times = build_sample_times(dur, scene_cuts, interval=interval, max_samples=max_samples)
    samples: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="ph-readthrough-") as tmp:
        tmp_dir = Path(tmp)
        for i, t in enumerate(times):
            jpg = tmp_dir / f"t{i}.jpg"
            if not extract_jpeg_at(video_path, t, jpg):
                samples.append({"t": t, "ok": False, "vision_score": 0, "reason": "抽帧失败"})
                continue
            try:
                res = score_frame(jpg, prompt=READTHROUGH_SCORE_PROMPT)
                samples.append(
                    {
                        "t": t,
                        "ok": True,
                        "vision_score": int(res.get("score") or 0),
                        "reason": str(res.get("reason") or "")[:40],
                    }
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("readthrough score t=%.2f failed: %s", t, exc)
                samples.append({"t": t, "ok": False, "vision_score": 0, "reason": str(exc)[:60]})

    blocks = _cluster_contiguous_blocks(samples, duration=dur)
    highlights = pack_contiguous_promo(blocks, target_sec=target, source_duration=dur)
    planner = "contiguous_pack"
    goal: Any = "连贯宣传片"
    title_text = ""

    planned = _plan_with_text_llm(
        samples,
        blocks,
        duration=dur,
        target_duration=target,
        user_brief=user_brief,
    )
    if planned and planned.get("highlights"):
        llm_hs = list(planned["highlights"])
        gaps_ok = True
        for i in range(1, len(llm_hs)):
            if float(llm_hs[i]["start"]) - float(llm_hs[i - 1]["end"]) > 10.0:
                gaps_ok = False
                break
        if gaps_ok and 1 <= len(llm_hs) <= MAX_CLIPS:
            highlights = llm_hs
            planner = str(planned.get("planner") or "agent_llm_contiguous")
            goal = planned.get("goal") or goal
            title_text = str(planned.get("title_text") or "")
        else:
            logger.info("readthrough keep rule pack: llm continuity check failed")

    scored_n = sum(1 for s in samples if s.get("ok"))
    return {
        "ok": scored_n > 0 and bool(highlights),
        "model": info.get("model"),
        "sample_count": len(times),
        "scored": scored_n,
        "samples": samples,
        "candidates": blocks,
        "highlights": highlights,
        "planner": planner,
        "goal": goal,
        "title_text": title_text,
        "packed_duration": round(
            sum(max(0.0, float(h.get("end") or 0) - float(h.get("start") or 0)) for h in highlights),
            2,
        ),
        "error": None if (scored_n > 0 and highlights) else "通读未能产出连贯片段",
    }
