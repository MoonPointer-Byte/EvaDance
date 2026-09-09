"""宣传片精彩集锦：音量 + 镜头切换 + ASR 关键词综合高光分析。"""

from __future__ import annotations

import logging
import math
import re
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from backend.plugins.tools_video_edit.service import _ffmpeg_bin, probe_duration
from backend.plugins.tools_video_review.service import resolve_ffmpeg_dir

logger = logging.getLogger(__name__)

# 宣传向关键词（中英）：命中则抬升附近时间窗得分
DEFAULT_KEYWORDS = [
    "精彩",
    "绝杀",
    "进球",
    "冠军",
    "胜利",
    "恭喜",
    "爆发",
    "高潮",
    "逆转",
    "封神",
    "神操作",
    "名场面",
    "加油",
    "冲啊",
    "太强了",
    "牛",
    "厉害",
    "燃",
    "震撼",
    "感动",
    "泪目",
    "首发",
    "发布",
    "新品",
    "品牌",
    "限时",
    "开业",
    "周年",
    "庆典",
    "盛典",
    "开场",
    "结局",
    "大结局",
    "表白",
    "求婚",
    "婚礼",
    "感谢",
    "欢迎",
    "介绍",
    "推荐",
    "优惠",
    "折扣",
    "活动",
    "福利",
    "惊喜",
    "独家",
    "重磅",
    "揭秘",
    "亮点",
    "核心",
    "优势",
    "体验",
    "效果",
    "对比",
    "前后",
    "变化",
    "升级",
    "创新",
    "专业",
    "品质",
    "服务",
    "团队",
    "客户",
    "案例",
    "成果",
    "荣誉",
    "获奖",
    "突破",
    "里程碑",
    "梦想",
    "坚持",
    "努力",
    "成功",
    "未来",
    "开始",
    "结束",
    "最后",
    "最美",
    "最好",
    "第一",
    "唯一",
    "wow",
    "amazing",
    "goal",
    "winner",
    "champion",
    "highlight",
    "launch",
    "new",
    "love",
    "best",
    "premium",
    "exclusive",
]


def _rms_windows(samples: list[float], sample_rate: int, window_sec: float) -> list[tuple[float, float, float]]:
    win = max(1, int(sample_rate * window_sec))
    out: list[tuple[float, float, float]] = []
    i = 0
    n = len(samples)
    while i < n:
        chunk = samples[i : i + win]
        if not chunk:
            break
        mean_sq = sum(x * x for x in chunk) / len(chunk)
        rms = math.sqrt(mean_sq)
        start = i / sample_rate
        end = min(n, i + len(chunk)) / sample_rate
        out.append((start, end, rms))
        i += win
    return out


def extract_mono_pcm(path: Path, *, sample_rate: int = 8000, max_seconds: float = 600.0) -> list[float]:
    ffdir = resolve_ffmpeg_dir("")
    if not ffdir:
        raise RuntimeError("未找到 ffmpeg")
    ffmpeg = _ffmpeg_bin(ffdir)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-t",
        f"{max_seconds:.1f}",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "f32le",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=180, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("音频分析超时") from exc
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", errors="ignore")[-300:]
        logger.error("promo-highlight: pcm 提取失败 path=%s err=%s", path, err)
        raise RuntimeError(f"音频提取失败: {err or proc.returncode}")
    raw = proc.stdout or b""
    if len(raw) < 4:
        return []
    count = len(raw) // 4
    return list(struct.unpack(f"<{count}f", raw[: count * 4]))


def detect_scene_cuts(path: Path, *, threshold: float = 0.32, max_seconds: float = 600.0) -> list[float]:
    """ffmpeg scene 过滤器，返回切镜时间点（秒）。失败则返回空列表。"""
    ffdir = resolve_ffmpeg_dir("")
    if not ffdir:
        return []
    ffmpeg = _ffmpeg_bin(ffdir)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-t",
        f"{max_seconds:.1f}",
        "-i",
        str(path),
        "-filter:v",
        f"select='gt(scene,{threshold})',showinfo",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=240, check=False)
    except subprocess.TimeoutExpired:
        logger.warning("promo-highlight: scene detect timeout path=%s", path)
        return []
    text = (proc.stderr or b"").decode("utf-8", errors="ignore")
    times: list[float] = []
    for m in re.finditer(r"pts_time:([0-9.]+)", text):
        try:
            times.append(float(m.group(1)))
        except ValueError:
            continue
    # 去重并排序
    uniq: list[float] = []
    for t in sorted(times):
        if not uniq or abs(t - uniq[-1]) > 0.35:
            uniq.append(round(t, 2))
    return uniq[:80]


def transcribe_segments(path: Path, *, max_seconds: float = 480.0) -> dict[str, Any]:
    """复用字幕提取模块做 ASR；长视频只取前 max_seconds，避免整片转写卡死。"""
    try:
        from backend.plugins.tools_subtitle_extract import service as se
    except Exception as exc:  # noqa: BLE001
        logger.warning("promo-highlight: 无法导入字幕模块: %s", exc)
        return {"ok": False, "segments": [], "error": "subtitle module unavailable"}

    try:
        settings = se.ensure_se_settings()
        provider = str(settings.get("asr_provider") or "local")
        if provider == "local" and not se.local_asr_available():
            return {"ok": False, "segments": [], "error": "local ASR unavailable (faster-whisper)"}

        ffdir = resolve_ffmpeg_dir("")
        if not ffdir:
            return {"ok": False, "segments": [], "error": "ffmpeg unavailable for ASR clip"}
        ffmpeg = _ffmpeg_bin(ffdir)
        cap = max(60.0, min(float(max_seconds or 480), 900.0))

        with tempfile.TemporaryDirectory(prefix="ph-asr-") as tmp:
            work = Path(tmp)
            # 关键视频先裁短音轨，避免整片 ffmpeg/whisper 跑十几分钟
            clip = work / "asr_clip.wav"
            cmd = [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-t",
                f"{cap:.1f}",
                "-i",
                str(path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "wav",
                str(clip),
            ]
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
            except subprocess.TimeoutExpired:
                return {"ok": False, "segments": [], "error": "ASR 音频裁剪超时"}
            if proc.returncode != 0 or not clip.is_file() or clip.stat().st_size < 1024:
                err = (proc.stderr or b"").decode("utf-8", errors="ignore")[-200:]
                return {"ok": False, "segments": [], "error": f"ASR 音频裁剪失败: {err or proc.returncode}"}

            if provider == "local":
                out = se._call_local_whisper(
                    clip,
                    model=str(settings.get("asr_model") or "base"),
                    language=settings.get("default_language") or "zh",
                )
                segs = out.get("segments") or []
                return {
                    "ok": True,
                    "provider": "local",
                    "model": out.get("model"),
                    "language": out.get("language"),
                    "text": out.get("text") or "",
                    "segments": segs,
                    "asr_cap_sec": cap,
                }

            from backend.services.module_settings import resolve_cred

            key = resolve_cred(settings.get("asr_api_key"), "SUBTITLE_ASR_API_KEY", "OPENAI_API_KEY")
            if not key:
                return {"ok": False, "segments": [], "error": "cloud ASR key missing"}
            # 云端仍走短 wav，避免超大文件上传
            raw = se._call_cloud_whisper(
                clip,
                api_base=str(settings.get("asr_api_base") or "https://api.openai.com/v1"),
                api_key=key,
                model=str(settings.get("asr_model") or "whisper-1"),
                language=settings.get("default_language") or "zh",
            )
            segs = se._normalize_segments(raw)
            return {
                "ok": True,
                "provider": "cloud",
                "model": settings.get("asr_model"),
                "language": raw.get("language"),
                "text": raw.get("text") or "",
                "segments": segs,
                "asr_cap_sec": cap,
            }
    except Exception as exc:  # noqa: BLE001
        logger.warning("promo-highlight: ASR 失败: %s", exc)
        return {"ok": False, "segments": [], "error": str(exc)[:240]}


def compact_reason(*parts: str) -> str:
    """合并 reason 标签，去掉重复与过长分数后缀。"""
    tags: list[str] = []
    for part in parts:
        text = (part or "").strip()
        if not text:
            continue
        for token in text.replace("；", "·").replace(";", "·").replace("+", "·").split("·"):
            t = token.strip()
            if not t:
                continue
            # 去掉 ×分数 / 过长说明
            head = t.split("×")[0].strip()
            if ":" in head and not head.startswith("关键词") and not head.startswith("视觉"):
                head = head.split(":", 1)[0].strip()
            if head.startswith("关键词:") or head.startswith("关键词："):
                kws = head.split(":", 1)[-1].split("：", 1)[-1]
                head = f"关键词:{','.join(kws.split(',')[:3])}"
            if head.startswith("视觉") and len(head) > 18:
                head = head[:18]
            if head and head not in tags:
                tags.append(head)
            if len(tags) >= 4:
                break
        if len(tags) >= 4:
            break
    return "·".join(tags)[:80]


def merge_segments(
    segments: list[dict[str, Any]],
    *,
    max_gap: float = 0.6,
) -> list[dict[str, Any]]:
    if not segments:
        return []
    ordered = sorted(segments, key=lambda s: float(s["start"]))
    merged: list[dict[str, Any]] = [dict(ordered[0])]
    for seg in ordered[1:]:
        last = merged[-1]
        if float(seg["start"]) <= float(last["end"]) + max_gap:
            last["end"] = max(float(last["end"]), float(seg["end"]))
            last["score"] = max(float(last.get("score") or 0), float(seg.get("score") or 0))
            last["reason"] = compact_reason(str(last.get("reason") or ""), str(seg.get("reason") or ""))
            captions = []
            for item in (last, seg):
                c = str(item.get("caption") or "").strip()
                if c and c not in captions:
                    captions.append(c)
            if captions:
                last["caption"] = " ".join(captions)[:120]
            for key in ("vision_score", "vision_reason", "vision_ok"):
                if key in seg and key not in last:
                    last[key] = seg[key]
        else:
            merged.append(dict(seg))
    for item in merged:
        item["reason"] = compact_reason(str(item.get("reason") or ""))
    return merged


def soft_duration_budget(target_sec: float) -> float:
    """目标时长软上限：允许略超，优先保证镜头完整。"""
    t = max(1.0, float(target_sec or 30))
    return round(min(t + 8.0, max(t * 1.15, t + 3.5)), 2)


def _norm01(vals: list[float]) -> list[float]:
    if not vals:
        return []
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        return [0.5 for _ in vals]
    return [(v - lo) / (hi - lo) for v in vals]


def _nearest(t: float, points: list[float], *, max_dist: float) -> float | None:
    if not points:
        return None
    best = min(points, key=lambda p: abs(p - t))
    return best if abs(best - t) <= max_dist else None


def snap_segment(
    start: float,
    end: float,
    *,
    duration: float,
    scene_times: list[float],
    asr_bounds: list[float],
    valley_times: list[float],
    min_len: float = 2.5,
    max_len: float = 8.0,
) -> tuple[float, float]:
    """把入出点吸到切镜 / ASR 句界 / 音量谷，并限制单段时长。"""
    s = max(0.0, float(start))
    e = min(float(duration), float(end))
    if e <= s:
        e = min(duration, s + min_len)

    snap_pts = sorted(set(scene_times + asr_bounds + valley_times))
    ns = _nearest(s, snap_pts, max_dist=0.85)
    ne = _nearest(e, snap_pts, max_dist=0.85)
    if ns is not None:
        s = max(0.0, ns)
    if ne is not None and ne > s + 0.4:
        e = min(duration, ne)

    span = e - s
    if span < min_len:
        mid = (s + e) / 2
        s = max(0.0, mid - min_len / 2)
        e = min(duration, s + min_len)
        if e - s < min_len:
            s = max(0.0, e - min_len)
    elif span > max_len:
        mid = (s + e) / 2
        s = max(0.0, mid - max_len / 2)
        e = min(duration, s + max_len)

    return round(s, 2), round(e, 2)


def pack_to_duration(
    candidates: list[dict[str, Any]],
    *,
    target_sec: float,
    source_duration: float,
    disperse_sec: float = 8.0,
) -> list[dict[str, Any]]:
    """按得分优先挑选，时间分散；可略超 soft budget。

    注：宣传片连贯成片请用 pack_coherent_highlights。
    """
    target = max(1.0, float(target_sec or 30))
    soft = soft_duration_budget(target)
    if not candidates:
        dur = min(target, max(1.0, source_duration))
        return [{"start": 0.0, "end": round(dur, 2), "score": 0.1, "reason": "未检测到明显峰值，使用片头兜底"}]

    picked: list[dict[str, Any]] = []
    total = 0.0
    zones = {"head": False, "mid": False, "tail": False}

    def _zone(mid: float) -> str:
        if source_duration <= 1:
            return "mid"
        r = mid / source_duration
        if r < 0.33:
            return "head"
        if r < 0.66:
            return "mid"
        return "tail"

    def _too_close(start: float, end: float) -> bool:
        mid = (start + end) / 2
        for p in picked:
            pm = (float(p["start"]) + float(p["end"])) / 2
            if abs(pm - mid) < disperse_sec:
                return True
        return False

    ordered = sorted(candidates, key=lambda s: float(s.get("score") or 0), reverse=True)
    for seg in ordered:
        if total >= soft - 1e-6:
            break
        start = float(seg["start"])
        end = float(seg["end"])
        span = max(0.1, end - start)
        if _too_close(start, end) and picked:
            continue
        if total >= target - 1e-6:
            if total + span <= soft + 1e-6 and span <= max(4.0, target * 0.2):
                picked.append(dict(seg))
                total += span
                zones[_zone((start + end) / 2)] = True
            continue
        if total + span <= soft + 1e-6:
            picked.append(dict(seg))
            total += span
            zones[_zone((start + end) / 2)] = True
            continue
        remain = soft - total
        if remain >= 2.5 and total < target * 0.85:
            clipped = dict(seg)
            clipped["end"] = round(start + remain, 2)
            if float(clipped["end"]) - start >= 0.8:
                picked.append(clipped)
                total += remain
                zones[_zone((start + float(clipped["end"])) / 2)] = True
        break

    if source_duration >= target * 1.5 and total < soft:
        for need in ("head", "mid", "tail"):
            if zones[need] or total >= soft:
                continue
            for seg in ordered:
                start = float(seg["start"])
                end = float(seg["end"])
                mid = (start + end) / 2
                if _zone(mid) != need or _too_close(start, end):
                    continue
                span = max(0.1, end - start)
                if total + span > soft + 1e-6:
                    continue
                picked.append(dict(seg))
                total += span
                zones[need] = True
                break

    return sorted(picked, key=lambda s: float(s["start"]))


def pack_promo_highlights(
    candidates: list[dict[str, Any]],
    *,
    target_sec: float,
    source_duration: float,
    max_clips: int | None = None,
    glue_gap: float = 4.5,
) -> list[dict[str, Any]]:
    """宣传片装箱：音量/切镜/ASR 找亮点，再粘合成少量可看连续段（填空隙、少跳切）。

    与 disperse 拼盘不同：邻近峰合并为一条时间轴；默认最多 2～3 段。
    """
    target = max(8.0, float(target_sec or 30))
    soft = soft_duration_budget(target)
    dur = max(0.5, float(source_duration or target))
    if max_clips is None:
        # 目标越短越要连贯：≤25s 只 1～2 段；更长最多 3 段
        max_clips = 2 if target <= 28 else 3
    max_clips = max(1, min(3, int(max_clips)))

    if not candidates:
        end = min(dur, target)
        return [{"start": 0.0, "end": round(end, 2), "score": 0.15, "reason": "规则兜底：片头连续段"}]

    # 1) 邻近亮点粘合：中间空隙保留 → 一段可连续观看
    glued = merge_segments([dict(c) for c in candidates], max_gap=glue_gap)
    blocks: list[dict[str, Any]] = []
    for b in glued:
        s = max(0.0, float(b["start"]) - 0.6)
        e = min(dur, float(b["end"]) + 0.8)
        span = e - s
        if span < 4.0:
            mid = (s + e) / 2
            s = max(0.0, mid - 2.5)
            e = min(dur, s + 5.0)
            span = e - s
        # 块内峰越多、越长，越适合做宣传主段
        density = min(0.2, span / 100.0)
        blocks.append(
            {
                **b,
                "start": round(s, 2),
                "end": round(e, 2),
                "score": round(float(b.get("score") or 0) + density, 3),
            }
        )

    ranked = sorted(blocks, key=lambda x: float(x.get("score") or 0), reverse=True)
    chrono = sorted(blocks, key=lambda x: float(x["start"]))

    def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
        return abs(float(a["start"]) - float(b["start"])) < 0.05 and abs(float(a["end"]) - float(b["end"])) < 0.05

    def _expand_window(seed: dict[str, Any]) -> dict[str, Any]:
        """围绕种子块向两侧吸收近邻，空隙一并纳入（不跳切）。"""
        idx = next(i for i, b in enumerate(chrono) if _same(b, seed))
        win_s = float(chrono[idx]["start"])
        win_e = float(chrono[idx]["end"])
        score = float(chrono[idx].get("score") or 0)
        reasons = [str(chrono[idx].get("reason") or "")]
        left, right = idx - 1, idx + 1
        # 吸收半径：目标越长可吸得更远，但仍限制在「同场戏」量级
        absorb = min(12.0, max(6.0, target * 0.35))

        while (win_e - win_s) < soft - 0.4 and (left >= 0 or right < len(chrono)):
            best = None
            best_side = ""
            best_cost = 1e9
            if left >= 0:
                gap = win_s - float(chrono[left]["end"])
                if 0 <= gap <= absorb:
                    cost = gap - float(chrono[left].get("score") or 0) * 2.0
                    if cost < best_cost:
                        best, best_side, best_cost = chrono[left], "L", cost
            if right < len(chrono):
                gap = float(chrono[right]["start"]) - win_e
                if 0 <= gap <= absorb:
                    cost = gap - float(chrono[right].get("score") or 0) * 2.0
                    if cost < best_cost:
                        best, best_side, best_cost = chrono[right], "R", cost
            if best is None:
                break
            if best_side == "L":
                win_s = min(win_s, float(best["start"]))
                left -= 1
            else:
                win_e = max(win_e, float(best["end"]))
                right += 1
            score = max(score, float(best.get("score") or 0))
            reasons.append(str(best.get("reason") or ""))
            if win_e - win_s >= soft:
                break

        # 不够长：向峰值更密的一侧拉长，保持单段连续
        span = win_e - win_s
        if span < target * 0.9:
            need = min(soft, max(target, span + 1.0)) - span
            if need > 0.4:
                # 看左右 8s 内是否还有候选得分
                left_mass = sum(
                    float(b.get("score") or 0)
                    for b in chrono
                    if float(b["end"]) <= win_s and win_s - float(b["end"]) <= 10
                )
                right_mass = sum(
                    float(b.get("score") or 0)
                    for b in chrono
                    if float(b["start"]) >= win_e and float(b["start"]) - win_e <= 10
                )
                if left_mass + right_mass < 1e-6:
                    ratio_l = 0.4
                else:
                    ratio_l = left_mass / (left_mass + right_mass)
                    ratio_l = min(0.7, max(0.3, ratio_l))
                win_s = max(0.0, win_s - need * ratio_l)
                win_e = min(dur, win_e + need * (1.0 - ratio_l))

        if win_e - win_s > soft + 0.05:
            # 超长：裁到 soft，但尽量保住种子中心
            mid = (float(seed["start"]) + float(seed["end"])) / 2
            win_s = max(0.0, mid - soft / 2)
            win_e = min(dur, win_s + soft)
            if win_e - win_s < soft and win_s > 0:
                win_s = max(0.0, win_e - soft)

        return {
            "start": round(win_s, 2),
            "end": round(win_e, 2),
            "score": round(score, 3),
            "reason": compact_reason("宣传主段", *reasons),
            "caption": str(seed.get("caption") or ""),
        }

    main = _expand_window(ranked[0])
    out: list[dict[str, Any]] = [main]
    used_score_floor = float(ranked[0].get("score") or 0) * 0.55

    # 2) 主段不够时再加次段：必须够长、够分，且与主段不重叠
    if max_clips >= 2 and (float(main["end"]) - float(main["start"])) < target * 0.88:
        remain = soft - (float(main["end"]) - float(main["start"]))
        if remain >= 6.5:
            for seed in ranked[1:]:
                if float(seed.get("score") or 0) < used_score_floor:
                    continue
                sec = _expand_window(seed)
                # 限制次段长度，避免两段都拉满导致碎感
                span2 = float(sec["end"]) - float(sec["start"])
                cap2 = min(remain, max(6.5, soft * 0.42))
                if span2 > cap2 + 0.05:
                    mid = (float(sec["start"]) + float(sec["end"])) / 2
                    sec["start"] = round(max(0.0, mid - cap2 / 2), 2)
                    sec["end"] = round(min(dur, float(sec["start"]) + cap2), 2)
                # 与主段重叠或过近（<3s）→ 尝试合并成一段（更连贯）
                ms, me = float(main["start"]), float(main["end"])
                ss, se = float(sec["start"]), float(sec["end"])
                if not (se <= ms or ss >= me):
                    # 重叠：并入主段
                    main = {
                        **main,
                        "start": round(min(ms, ss), 2),
                        "end": round(min(dur, max(me, se)), 2),
                        "score": max(float(main.get("score") or 0), float(sec.get("score") or 0)),
                        "reason": compact_reason(str(main.get("reason") or ""), str(sec.get("reason") or "")),
                    }
                    if float(main["end"]) - float(main["start"]) > soft:
                        mid = (float(main["start"]) + float(main["end"])) / 2
                        main["start"] = round(max(0.0, mid - soft / 2), 2)
                        main["end"] = round(min(dur, float(main["start"]) + soft), 2)
                    out = [main]
                    break
                gap = ss - me if ss >= me else ms - se
                if gap <= 3.5:
                    # 过近：填缝合成一段
                    main = {
                        **main,
                        "start": round(min(ms, ss), 2),
                        "end": round(max(me, se), 2),
                        "score": max(float(main.get("score") or 0), float(sec.get("score") or 0)),
                        "reason": compact_reason("邻段粘合", str(main.get("reason") or ""), str(sec.get("reason") or "")),
                    }
                    if float(main["end"]) - float(main["start"]) > soft:
                        mid = (float(main["start"]) + float(main["end"])) / 2
                        main["start"] = round(max(0.0, mid - soft / 2), 2)
                        main["end"] = round(min(dur, float(main["start"]) + soft), 2)
                    out = [main]
                    break
                if gap < 4.0:
                    continue
                sec["reason"] = compact_reason("宣传次段", str(sec.get("reason") or ""))
                out.append(sec)
                out = sorted(out, key=lambda x: float(x["start"]))
                break

    # 3) 目标很长且仍缺时长：最多再加第三段
    total = sum(float(x["end"]) - float(x["start"]) for x in out)
    if max_clips >= 3 and total < target * 0.85 and len(out) < 3:
        remain = soft - total
        if remain >= 6.0:
            for seed in ranked:
                if any(
                    abs((float(seed["start"]) + float(seed["end"])) / 2 - (float(o["start"]) + float(o["end"])) / 2) < 8
                    for o in out
                ):
                    continue
                if float(seed.get("score") or 0) < used_score_floor:
                    continue
                sec = _expand_window(seed)
                span2 = min(remain, float(sec["end"]) - float(sec["start"]), soft * 0.35)
                if span2 < 5.5:
                    continue
                mid = (float(sec["start"]) + float(sec["end"])) / 2
                sec["start"] = round(max(0.0, mid - span2 / 2), 2)
                sec["end"] = round(min(dur, float(sec["start"]) + span2), 2)
                # 不与已有段重叠
                if any(not (float(sec["end"]) <= float(o["start"]) or float(sec["start"]) >= float(o["end"])) for o in out):
                    continue
                sec["reason"] = compact_reason("宣传补段", str(seed.get("reason") or ""))
                out.append(sec)
                break

    out = sorted(out, key=lambda x: float(x["start"]))
    # 末道：过近段再粘一次
    merged: list[dict[str, Any]] = []
    for seg in out:
        if merged and float(seg["start"]) - float(merged[-1]["end"]) <= 2.8:
            merged[-1]["end"] = round(max(float(merged[-1]["end"]), float(seg["end"])), 2)
            merged[-1]["score"] = max(float(merged[-1].get("score") or 0), float(seg.get("score") or 0))
            merged[-1]["reason"] = compact_reason(str(merged[-1].get("reason") or ""), str(seg.get("reason") or ""))
        else:
            merged.append(dict(seg))

    return fit_highlights_to_target(merged, target_sec=target)


def pack_coherent_highlights(
    candidates: list[dict[str, Any]],
    *,
    target_sec: float,
    source_duration: float,
    max_clips: int = 2,
    neighbor_gap: float = 6.0,
) -> list[dict[str, Any]]:
    """兼容入口：宣传片连贯装箱统一走 pack_promo_highlights。"""
    return pack_promo_highlights(
        candidates,
        target_sec=target_sec,
        source_duration=source_duration,
        max_clips=max_clips,
        glue_gap=neighbor_gap,
    )


def fit_highlights_to_target(
    highlights: list[dict[str, Any]],
    *,
    target_sec: float,
) -> list[dict[str, Any]]:
    target = max(1.0, float(target_sec or 30))
    soft = soft_duration_budget(target)
    if not highlights:
        return []
    ordered = sorted((dict(s) for s in highlights if isinstance(s, dict)), key=lambda s: float(s.get("start") or 0))
    total = sum(max(0.0, float(s.get("end") or 0) - float(s.get("start") or 0)) for s in ordered)
    if total <= soft + 0.08:
        return ordered
    keep: list[dict[str, Any]] = []
    acc = 0.0
    for seg in ordered:
        start = float(seg.get("start") or 0)
        end = float(seg.get("end") or 0)
        span = max(0.0, end - start)
        if span <= 0:
            continue
        if acc >= soft:
            break
        if acc + span <= soft + 1e-6:
            keep.append(seg)
            acc += span
            continue
        remain = soft - acc
        if remain < 1.2:
            break
        clipped = dict(seg)
        clipped["end"] = round(start + remain, 2)
        keep.append(clipped)
        break
    return keep


def _keyword_hits(text: str, keywords: list[str]) -> list[str]:
    low = text.lower()
    hits = []
    for kw in keywords:
        k = kw.strip()
        if not k:
            continue
        if k.lower() in low or k in text:
            hits.append(k)
    return hits


def analyze_highlights(
    path: Path,
    *,
    target_duration: float = 30.0,
    window_sec: float = 1.0,
    pad_sec: float = 1.0,
    use_asr: bool = True,
    use_scene: bool = True,
    keywords: list[str] | None = None,
    w_vol: float = 0.45,
    w_scene: float = 0.25,
    w_sem: float = 0.30,
) -> dict[str, Any]:
    """亮点片段：ffmpeg 音量峰 + 切镜 + ASR 融合，再按目标时长分散装箱。"""
    ffdir = resolve_ffmpeg_dir("")
    if not ffdir:
        raise RuntimeError("未找到 ffmpeg，无法分析视频")
    duration = probe_duration(path, ffdir)
    if duration <= 0.5:
        raise RuntimeError("无法读取视频时长或文件过短")

    methods: list[str] = ["event_fusion"]
    sample_rate = 8000
    # 超长片只采样前段：音量/切镜最多 12 分钟，ASR 最多 8 分钟（防整片转写卡死）
    if duration >= 3600:
        analyze_cap = min(duration, 720.0)
        asr_cap = 360.0
    elif duration >= 1200:
        analyze_cap = min(duration, 600.0)
        asr_cap = 480.0
    else:
        analyze_cap = min(duration, 600.0)
        asr_cap = min(duration, 480.0)
    samples = extract_mono_pcm(path, sample_rate=sample_rate, max_seconds=analyze_cap)
    windows = _rms_windows(samples, sample_rate, window_sec) if samples else []
    methods.append("volume_rms")

    scene_times = detect_scene_cuts(path, max_seconds=analyze_cap) if use_scene else []
    if scene_times:
        methods.append("scene_cut")

    asr: dict[str, Any] = {"ok": False, "segments": [], "text": ""}
    if use_asr:
        asr = transcribe_segments(path, max_seconds=asr_cap)
        if asr.get("ok"):
            methods.append(f"asr_{asr.get('provider') or 'whisper'}")
        elif asr.get("error"):
            methods.append("asr_skipped")

    kw_list = keywords if keywords is not None else DEFAULT_KEYWORDS

    mean = 0.0
    threshold = 0.0
    valley_times: list[float] = []
    vol_events: list[dict[str, Any]] = []
    if windows:
        rms_vals = [w[2] for w in windows]
        mean = sum(rms_vals) / len(rms_vals)
        var = sum((x - mean) ** 2 for x in rms_vals) / len(rms_vals)
        std = math.sqrt(var) if var > 0 else 0.0
        # 经典音量峰：均值 + 0.55σ，保证能召回高潮声浪
        threshold = mean + 0.55 * std
        for start, end, rms in windows:
            if rms < mean * 0.55:
                valley_times.append(round((start + end) / 2, 2))
            if rms < threshold:
                continue
            vol_events.append(
                {
                    "start": max(0.0, start - pad_sec),
                    "end": min(duration, end + pad_sec),
                    "vol_raw": float(rms / (mean + 1e-6)),
                    "tags": ["音量"],
                    "caption": "",
                }
            )

    scene_events: list[dict[str, Any]] = []
    if scene_times:
        cluster: list[float] = [scene_times[0]]
        for t in scene_times[1:]:
            if t - cluster[-1] <= 2.2:
                cluster.append(t)
            else:
                dens = min(1.0, len(cluster) / 4.0)
                scene_events.append(
                    {
                        "start": max(0.0, cluster[0] - 0.6),
                        "end": min(duration, cluster[-1] + 3.2),
                        "scene_raw": dens,
                        "tags": ["切镜"],
                        "caption": "",
                    }
                )
                cluster = [t]
        dens = min(1.0, len(cluster) / 4.0)
        scene_events.append(
            {
                "start": max(0.0, cluster[0] - 0.6),
                "end": min(duration, cluster[-1] + 3.2),
                "scene_raw": dens,
                "tags": ["切镜"],
                "caption": "",
            }
        )

    asr_hits: list[dict[str, Any]] = []
    asr_bounds: list[float] = []
    sem_events: list[dict[str, Any]] = []
    for seg in asr.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        s = float(seg.get("start") or 0)
        e = float(seg.get("end") or s)
        asr_bounds.extend([s, e])
        hits = _keyword_hits(text, kw_list)
        strength = 0.0
        tags: list[str] = []
        if hits:
            strength = min(1.0, 0.45 + 0.2 * len(hits))
            tags = ["关键词"]
            asr_hits.append({"start": s, "end": e, "text": text, "keywords": hits})
        elif len(text) >= 10:
            strength = 0.22
            tags = ["对白"]
        else:
            continue
        sem_events.append(
            {
                "start": max(0.0, s - 0.5),
                "end": min(duration, e + 1.5),
                "sem_raw": strength,
                "tags": tags,
                "caption": text[:80],
                "keywords": hits,
            }
        )

    raw_pool = vol_events + scene_events + sem_events
    if not raw_pool:
        raw_pool = [
            {
                "start": 0.0,
                "end": min(duration, max(8.0, float(target_duration or 30))),
                "vol_raw": 0.2,
                "tags": ["兜底"],
                "caption": "",
            }
        ]

    rough = merge_segments(
        [
            {
                "start": float(ev["start"]),
                "end": float(ev["end"]),
                "score": float(ev.get("vol_raw") or ev.get("scene_raw") or ev.get("sem_raw") or 0.2),
                "reason": "+".join(ev.get("tags") or []) or "综合",
                "caption": ev.get("caption") or "",
            }
            for ev in raw_pool
        ],
        max_gap=0.9,
    )

    fused: list[dict[str, Any]] = []
    for seg in rough:
        s0, e0 = float(seg["start"]), float(seg["end"])
        vols = [float(ev["vol_raw"]) for ev in vol_events if "vol_raw" in ev and not (ev["end"] < s0 or ev["start"] > e0)]
        scns = [float(ev["scene_raw"]) for ev in scene_events if "scene_raw" in ev and not (ev["end"] < s0 or ev["start"] > e0)]
        sems = [float(ev["sem_raw"]) for ev in sem_events if "sem_raw" in ev and not (ev["end"] < s0 or ev["start"] > e0)]
        captions = [str(ev.get("caption") or "") for ev in sem_events if ev.get("caption") and not (ev["end"] < s0 or ev["start"] > e0)]
        tags = []
        if vols:
            tags.append("音量")
        if scns:
            tags.append("切镜")
        if any("关键词" in (ev.get("tags") or []) for ev in sem_events if not (ev["end"] < s0 or ev["start"] > e0)):
            tags.append("关键词")
        elif sems:
            tags.append("对白")
        fused.append(
            {
                "start": s0,
                "end": e0,
                "vol_raw": max(vols) if vols else 0.0,
                "scene_raw": max(scns) if scns else 0.0,
                "sem_raw": max(sems) if sems else 0.0,
                "tags": tags or ["综合"],
                "caption": (captions[0] if captions else "")[:80],
            }
        )

    vol_n = _norm01([f["vol_raw"] for f in fused])
    scn_n = _norm01([f["scene_raw"] for f in fused])
    sem_n = _norm01([f["sem_raw"] for f in fused])
    wv, ws, wm = w_vol, (w_scene if use_scene else 0.0), (w_sem if use_asr else 0.0)
    wsum = wv + ws + wm or 1.0
    wv, ws, wm = wv / wsum, ws / wsum, wm / wsum

    candidates: list[dict[str, Any]] = []
    for i, f in enumerate(fused):
        score = wv * vol_n[i] + ws * scn_n[i] + wm * sem_n[i]
        signals = sum(1 for x in (f["vol_raw"], f["scene_raw"], f["sem_raw"]) if x > 0)
        # 多信号共振加分（音量+切镜 / 音量+ASR 更像真亮点）
        if signals >= 2:
            score = min(1.0, score + 0.08 * (signals - 1))
        s, e = snap_segment(
            f["start"],
            f["end"],
            duration=duration,
            scene_times=scene_times,
            asr_bounds=asr_bounds,
            valley_times=valley_times,
            min_len=3.2,
            max_len=10.0,
        )
        if e - s < 2.0:
            continue
        candidates.append(
            {
                "start": s,
                "end": e,
                "score": round(float(score), 3),
                "reason": "·".join(f["tags"]),
                "caption": f.get("caption") or "",
                "scores": {"vol": round(vol_n[i], 3), "scene": round(scn_n[i], 3), "sem": round(sem_n[i], 3)},
            }
        )

    # 邻近峰先粘一层，避免装箱前过于碎片
    candidates = merge_segments(candidates, max_gap=2.0)
    normalized: list[dict[str, Any]] = []
    for seg in candidates:
        s, e = snap_segment(
            float(seg["start"]),
            float(seg["end"]),
            duration=duration,
            scene_times=scene_times,
            asr_bounds=asr_bounds,
            valley_times=valley_times,
            min_len=3.5,
            max_len=12.0,
        )
        if e - s < 2.5:
            continue
        normalized.append({**seg, "start": s, "end": e, "reason": compact_reason(str(seg.get("reason") or ""))})

    dedup: list[dict[str, Any]] = []
    for seg in sorted(normalized, key=lambda x: float(x.get("score") or 0), reverse=True):
        mid = (float(seg["start"]) + float(seg["end"])) / 2
        if any(abs(mid - (float(d["start"]) + float(d["end"])) / 2) < 2.2 for d in dedup):
            continue
        dedup.append(seg)
    normalized = sorted(dedup, key=lambda x: float(x["start"]))[:50]

    target = max(8.0, min(float(target_duration or 30), duration))
    # 常规规则：信号找亮点 + 宣传片连贯装箱（填空隙、少跳切）
    highlights = pack_promo_highlights(normalized, target_sec=target, source_duration=duration)
    methods.append("promo_pack")
    return {
        "duration": round(duration, 3),
        "method": "+".join(methods),
        "methods": methods,
        "fusion": {"w_vol": round(wv, 3), "w_scene": round(ws, 3), "w_sem": round(wm, 3)},
        "window_sec": window_sec,
        "mean_rms": round(mean, 5) if windows else None,
        "threshold": round(threshold, 5) if windows else None,
        "scene_cuts": scene_times[:40],
        "asr": {
            "ok": bool(asr.get("ok")),
            "provider": asr.get("provider"),
            "error": asr.get("error"),
            "hit_count": len(asr_hits),
            "hits": asr_hits[:20],
            "segment_count": len(asr.get("segments") or []),
            "text_preview": str(asr.get("text") or "")[:800],
        },
        "events": {"volume": len(vol_events), "scene": len(scene_events), "semantic": len(sem_events)},
        "candidates": normalized,
        "highlights": highlights,
    }


def analyze_volume_highlights(path: Path, **kwargs: Any) -> dict[str, Any]:
    return analyze_highlights(path, use_asr=False, use_scene=True, **kwargs)


def build_video_brief(
    analysis: dict[str, Any],
    *,
    job_id: str = "",
    title: str = "",
    target_duration: float = 30,
    user_brief: str = "",
    width: int = 1080,
    height: int = 1920,
) -> dict[str, Any]:
    cands = []
    for i, c in enumerate(analysis.get("candidates") or []):
        if not isinstance(c, dict):
            continue
        cands.append(
            {
                "id": f"c{i}",
                "start": float(c.get("start") or 0),
                "end": float(c.get("end") or 0),
                "score": float(c.get("score") or 0),
                "reason": str(c.get("reason") or "")[:80],
                "caption": str(c.get("caption") or "")[:100],
            }
        )
        if len(cands) >= 24:
            break
    asr = analysis.get("asr") if isinstance(analysis.get("asr"), dict) else {}
    return {
        "job_id": job_id,
        "title": title,
        "duration": float(analysis.get("duration") or 0),
        "target_duration": float(target_duration or 30),
        "soft_budget": soft_duration_budget(float(target_duration or 30)),
        "width": int(width or 1080),
        "height": int(height or 1920),
        "user_brief": (user_brief or "").strip()[:500],
        "methods": analysis.get("methods") or [],
        "scene_cuts": (analysis.get("scene_cuts") or [])[:30],
        "asr_preview": str(asr.get("text_preview") or "")[:800],
        "asr_hits": (asr.get("hits") or [])[:12],
        "candidates": cands,
        "rule_highlights": analysis.get("highlights") or [],
        "instruction": (
            "根据 user_brief 与 candidates 选出宣传片镜头。优先从 candidates 选择；输出 JSON："
            '{"goal":"...","clips":[{"start":0,"end":0,"role":"hook|build|climax|end","why":"...","from":"pool|free"}],'
            '"title_text":"...","caption_policy":"keep_asr_on_climax|none"}'
        ),
    }
