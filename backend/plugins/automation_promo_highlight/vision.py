"""宣传片高光：视觉 LLM 打分（复用视频审核 Gemini 通道）。"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path
from typing import Any

from backend.plugins.automation_promo_highlight.analyzer import compact_reason
from backend.plugins.tools_video_edit.service import _ffmpeg_bin
from backend.plugins.tools_video_review.service import resolve_ffmpeg_dir
from backend.services.module_settings import resolve_cred

logger = logging.getLogger(__name__)

SCORE_PROMPT = (
    "你是短视频宣传片剪辑顾问。根据这一帧画面，评估它作为「宣传高光片段」的价值。"
    "考虑：冲击力、情绪、主体清晰、是否适合做短视频封面/高潮。"
    "只输出 JSON：{\"score\":1到10的整数,\"reason\":\"不超过20字中文\"}"
)


def vision_available() -> dict[str, Any]:
    try:
        from backend.plugins.tools_video_review import service as vr

        row = vr.ensure_vr_settings()
        key = resolve_cred(row.get("api_key"), "VIDEO_REVIEW_API_KEY") or ""
        model = resolve_cred(row.get("model_name"), "VIDEO_REVIEW_MODEL") or "gemini-3.5-flash-lite"
        base = resolve_cred(row.get("api_base_url"), "VIDEO_REVIEW_BASE_URL") or "https://api.exchangetoken.ai/v1"
        return {
            "ok": bool(key),
            "model": model,
            "base_url": base,
            "error": None if key else "VIDEO_REVIEW_API_KEY / 视频审核配置缺失",
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "model": None, "base_url": None, "error": str(exc)[:200]}


def _apply_drama_env() -> None:
    """把视频审核凭证写入 check_dramas 模块全局（其启动时读 env）。"""
    import itertools

    from backend.integrations.video_review import check_dramas as cd
    from backend.plugins.tools_video_review import service as vr

    row = vr.ensure_vr_settings()
    base = resolve_cred(row.get("api_base_url"), "VIDEO_REVIEW_BASE_URL") or "https://api.exchangetoken.ai/v1"
    key = resolve_cred(row.get("api_key"), "VIDEO_REVIEW_API_KEY") or ""
    model = resolve_cred(row.get("model_name"), "VIDEO_REVIEW_MODEL") or "gemini-3.5-flash-lite"
    if not key:
        raise RuntimeError("视觉打分需要配置视频审核 API Key")
    keys = [k.strip() for k in key.replace("\n", ",").split(",") if k.strip()]
    os.environ["DRAMA_BASE_URL"] = base
    os.environ["DRAMA_API_KEY"] = keys[0]
    os.environ["DRAMA_API_KEYS"] = ",".join(keys)
    os.environ["DRAMA_MODEL"] = model
    cd.BASE_URL = base
    cd.MODEL = model
    cd.API_KEYS = keys
    cd.API_KEY = keys[0]
    cd._KEY_CYCLE = itertools.cycle(range(len(keys)))


def extract_jpeg_at(path: Path, t: float, out: Path, *, width: int = 512) -> bool:
    ffdir = resolve_ffmpeg_dir("")
    if not ffdir:
        return False
    ffmpeg = _ffmpeg_bin(ffdir)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, t):.3f}",
        "-i",
        str(path),
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:-1",
        str(out),
    ]
    import subprocess

    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
    except subprocess.TimeoutExpired:
        return False
    return proc.returncode == 0 and out.is_file() and out.stat().st_size > 0


def score_frame(image_path: Path, *, prompt: str | None = None) -> dict[str, Any]:
    from backend.integrations.video_review.check_dramas import ask_model, parse_json_reply

    _apply_drama_env()
    text = ask_model(prompt or SCORE_PROMPT, str(image_path), max_tokens=180)
    data = parse_json_reply(text) or {}
    try:
        score = int(data.get("score") or 0)
    except (TypeError, ValueError):
        score = 0
    score = max(1, min(10, score)) if score else 0
    reason = str(data.get("reason") or "").strip()[:40]
    return {"score": score, "reason": reason, "raw": (text or "")[:200]}


def score_candidates(
    video_path: Path,
    candidates: list[dict[str, Any]],
    *,
    max_items: int = 8,
) -> dict[str, Any]:
    """对候选高光抽中帧做视觉打分，写回 vision_score / 提升 score。"""
    info = vision_available()
    if not info.get("ok"):
        return {"ok": False, "error": info.get("error"), "scored": 0, "items": []}

    # 优先打分最高的若干候选
    ordered = sorted(candidates, key=lambda s: float(s.get("score") or 0), reverse=True)[: max(1, max_items)]
    scored_items: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="ph-vision-") as tmp:
        tmp_dir = Path(tmp)
        for i, seg in enumerate(ordered):
            start = float(seg.get("start") or 0)
            end = float(seg.get("end") or start)
            mid = (start + end) / 2.0
            jpg = tmp_dir / f"c{i}.jpg"
            if not extract_jpeg_at(video_path, mid, jpg):
                scored_items.append({**seg, "vision_score": 0, "vision_reason": "抽帧失败", "vision_ok": False})
                continue
            try:
                res = score_frame(jpg)
                v = int(res.get("score") or 0)
                # 视觉分映射到加成：1→0，10→+1.8
                boost = max(0.0, (v - 4) * 0.3)
                new_score = round(float(seg.get("score") or 0) + boost, 3)
                reason = str(seg.get("reason") or "")
                vreason = str(res.get("reason") or "")
                tag = f"视觉{v}"
                if vreason:
                    tag = f"视觉{v}:{vreason}"
                merged_reason = compact_reason(reason, tag)
                updated = {
                    **seg,
                    "score": new_score,
                    "vision_score": v,
                    "vision_reason": vreason,
                    "vision_ok": True,
                    "reason": merged_reason,
                }
                scored_items.append(updated)
                # 写回原列表对象
                seg.update(updated)
            except Exception as exc:  # noqa: BLE001
                logger.warning("promo-highlight vision score failed: %s", exc)
                scored_items.append({**seg, "vision_score": 0, "vision_reason": str(exc)[:80], "vision_ok": False})

    return {
        "ok": True,
        "model": info.get("model"),
        "scored": sum(1 for x in scored_items if x.get("vision_ok")),
        "items": scored_items,
    }
