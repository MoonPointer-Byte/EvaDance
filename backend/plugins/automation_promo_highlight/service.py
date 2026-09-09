"""宣传片精彩集锦自动化：上传 → 高光分析 → 确认 → 调用视频剪辑导出。"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.db import execute, fetchall, fetchone
from backend.plugins.automation_promo_highlight.analyzer import (
    analyze_highlights,
    build_video_brief,
    fit_highlights_to_target,
    pack_promo_highlights,
)
from backend.plugins.automation_promo_highlight.plan import apply_edit_plan, suggest_plan_with_llm
from backend.plugins.automation_promo_highlight.readthrough import run_readthrough
from backend.plugins.automation_promo_highlight.vision import score_candidates, vision_available
from backend.plugins.tools_video_edit import service as ve
from backend.plugins.tools_video_review.service import resolve_ffmpeg_dir
from backend.services.module_settings import module_data_dir, write_json

logger = logging.getLogger(__name__)

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma"}

QUALITY_PRESETS = {
    "fast": {"use_asr": False, "use_scene": True, "use_vision": False, "use_readthrough": False},
    "standard": {"use_asr": True, "use_scene": True, "use_vision": False, "use_readthrough": False},
    "premium": {"use_asr": True, "use_scene": True, "use_vision": True, "use_readthrough": False},
    "readthrough": {"use_asr": True, "use_scene": True, "use_vision": False, "use_readthrough": True},
}

# 对外三条路线（UI）→ 内部 quality/pipeline
ROUTE_PRESETS = {
    "rules": {"quality": "standard", "pipeline": "rules", "label": "常规规则"},
    "plan_file": {"quality": "standard", "pipeline": "plan_file", "label": "规则文件"},
    "ai": {"quality": "readthrough", "pipeline": "rules", "label": "AI分析"},
}

_job_lock = threading.Lock()
_running: set[str] = set()
_options: dict[str, dict[str, Any]] = {}  # job_id -> runtime options
_orphan_kicked: set[str] = set()


def resolve_quality_preset(quality: str = "standard") -> dict[str, bool]:
    key = (quality or "standard").strip().lower()
    return dict(QUALITY_PRESETS.get(key) or QUALITY_PRESETS["standard"])


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def uploads_root() -> Path:
    return module_data_dir("automation", "promo-highlight", "uploads")


def jobs_root() -> Path:
    return module_data_dir("automation", "promo-highlight", "jobs")


def exports_link_root() -> Path:
    return module_data_dir("automation", "promo-highlight", "exports")


def ensure_dirs() -> None:
    uploads_root()
    jobs_root()
    exports_link_root()


def _ensure_tables() -> None:
    execute(
        """
        CREATE TABLE IF NOT EXISTS ph_jobs (
          id BIGINT PRIMARY KEY AUTO_INCREMENT,
          job_id VARCHAR(32) NOT NULL,
          title VARCHAR(255) NULL,
          status VARCHAR(32) NOT NULL DEFAULT 'uploaded',
          source_path TEXT NULL,
          source_name VARCHAR(255) NULL,
          duration_sec DOUBLE NULL,
          target_duration DOUBLE NULL DEFAULT 30,
          width INT NULL DEFAULT 1080,
          height INT NULL DEFAULT 1920,
          title_text VARCHAR(255) NULL,
          highlights_json LONGTEXT NULL,
          analysis_json LONGTEXT NULL,
          project_id VARCHAR(32) NULL,
          asset_id VARCHAR(32) NULL,
          export_job_id VARCHAR(32) NULL,
          export_path TEXT NULL,
          error_summary TEXT NULL,
          created_at DATETIME NULL,
          updated_at DATETIME NULL,
          UNIQUE KEY uk_ph_job (job_id),
          KEY idx_ph_status (status),
          KEY idx_ph_created (created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )


def _safe_name(name: str) -> str:
    base = Path(name or "video.bin").name
    cleaned = "".join(ch if ch.isalnum() or ch in "._- ()[]" else "_" for ch in base)
    return (cleaned or "video.bin")[:180]


def _parse_json(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:  # noqa: BLE001
        return default


def _opts_path(job_id: str) -> Path:
    return jobs_root() / f"{job_id}.json"


def _load_options(job_id: str) -> dict[str, Any]:
    cached = _options.get(job_id)
    if cached is not None:
        return cached
    raw = {}
    p = _opts_path(job_id)
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            raw = {}
    opts = {
        "use_asr": bool(raw.get("use_asr", True)),
        "use_scene": bool(raw.get("use_scene", True)),
        "use_vision": bool(raw.get("use_vision", False)),
        "use_readthrough": bool(raw.get("use_readthrough", False)),
        "quality": str(raw.get("quality") or "standard"),
        "pipeline": str(raw.get("pipeline") or "rules"),
        "route": str(raw.get("route") or "rules"),
        "user_brief": str(raw.get("user_brief") or ""),
        "bgm_path": str(raw.get("bgm_path") or ""),
        "bgm_name": str(raw.get("bgm_name") or ""),
        "bgm_volume": float(raw.get("bgm_volume") or 0.35),
    }
    _options[job_id] = opts
    return opts


def _save_options(job_id: str, **patch: Any) -> dict[str, Any]:
    opts = {**_load_options(job_id), **patch}
    _options[job_id] = opts
    payload = {"job_id": job_id, **opts}
    write_json(_opts_path(job_id), payload)
    return opts


def _row_to_job(row: dict[str, Any]) -> dict[str, Any]:
    highlights = _parse_json(row.get("highlights_json"), [])
    analysis = _parse_json(row.get("analysis_json"), {})
    job_id = str(row.get("job_id") or "")
    opts = _load_options(job_id) if job_id else {}
    return {
        "ok": True,
        "job_id": row.get("job_id"),
        "title": row.get("title"),
        "status": row.get("status"),
        "source_name": row.get("source_name"),
        "duration_sec": float(row.get("duration_sec") or 0),
        "target_duration": float(row.get("target_duration") or 30),
        "width": int(row.get("width") or 1080),
        "height": int(row.get("height") or 1920),
        "title_text": row.get("title_text") or "",
        "highlights": highlights if isinstance(highlights, list) else [],
        "analysis": analysis if isinstance(analysis, dict) else {},
        "method": (analysis.get("method") if isinstance(analysis, dict) else "") or "",
        "use_vision": bool(opts.get("use_vision")),
        "use_readthrough": bool(opts.get("use_readthrough")),
        "quality": str(opts.get("quality") or "standard"),
        "pipeline": str(opts.get("pipeline") or "rules"),
        "route": str(opts.get("route") or "rules"),
        "user_brief": str(opts.get("user_brief") or ""),
        "bgm_name": str(opts.get("bgm_name") or ""),
        "bgm_volume": float(opts.get("bgm_volume") or 0.35),
        "soft_budget": round(
            min(
                float(row.get("target_duration") or 30) + 8.0,
                max(float(row.get("target_duration") or 30) * 1.15, float(row.get("target_duration") or 30) + 3.5),
            ),
            2,
        ),
        "project_id": row.get("project_id") or "",
        "asset_id": row.get("asset_id") or "",
        "export_job_id": row.get("export_job_id") or "",
        "export_path": row.get("export_path") or "",
        "error_summary": row.get("error_summary") or "",
        "created_at": str(row.get("created_at") or "") or None,
        "updated_at": str(row.get("updated_at") or "") or None,
    }


def _recover_orphan_analyzing() -> None:
    """热重载会杀死 daemon 分析线程，任务会永久停在 analyzing。自动踢回重跑。"""
    try:
        rows = fetchall("SELECT job_id, updated_at FROM ph_jobs WHERE status=%s", ("analyzing",)) or []
    except Exception:  # noqa: BLE001
        return
    now = datetime.now()
    for row in rows:
        jid = str(row.get("job_id") or "")
        if not jid:
            continue
        with _job_lock:
            if jid in _running:
                _orphan_kicked.discard(jid)
                continue
        updated = row.get("updated_at")
        age_ok = True
        if isinstance(updated, datetime):
            age_ok = (now - updated).total_seconds() >= 20
        if not age_ok:
            continue
        if jid in _orphan_kicked:
            continue
        _orphan_kicked.add(jid)
        logger.warning("promo-highlight: 恢复孤儿分析任务 job=%s", jid)
        threading.Thread(target=_analyze_job_thread, args=(jid, False), daemon=True).start()


def meta() -> dict[str, Any]:
    _ensure_tables()
    ensure_dirs()
    _recover_orphan_analyzing()
    ffdir = resolve_ffmpeg_dir("")
    if not ffdir:
        logger.error("promo-highlight: 未找到 ffmpeg")
    asr_ok = False
    asr_provider = ""
    try:
        from backend.plugins.tools_subtitle_extract import service as se

        settings = se.ensure_se_settings()
        asr_provider = str(settings.get("asr_provider") or "local")
        if asr_provider == "local":
            asr_ok = bool(se.local_asr_available())
        else:
            from backend.services.module_settings import resolve_cred

            asr_ok = bool(resolve_cred(settings.get("asr_api_key"), "SUBTITLE_ASR_API_KEY", "OPENAI_API_KEY"))
    except Exception:  # noqa: BLE001
        asr_ok = False
    vision = vision_available()
    agent_ready = False
    try:
        from backend.plugins.agent_orchestrator.llm_client import llm_configured

        agent_ready = bool(llm_configured())
    except Exception:  # noqa: BLE001
        agent_ready = False
    out = {
        "ok": True,
        "feature": "promo-highlight",
        "ffmpeg_available": bool(ffdir),
        "asr_available": asr_ok,
        "asr_provider": asr_provider or None,
        "vision_available": bool(vision.get("ok")),
        "vision_model": vision.get("model"),
        "vision_error": vision.get("error"),
        "defaults": {
            "target_duration": 30,
            "width": 1080,
            "height": 1920,
            "confirm_required": True,
            "route": "rules",
            "quality": "standard",
            "pipeline": "rules",
            "use_asr": True,
            "use_scene": True,
            "use_vision": False,
            "bgm_volume": 0.35,
        },
        "routes": [
            {"id": "rules", "label": "常规规则", "desc": "音量+切镜+ASR 事件融合"},
            {"id": "plan_file", "label": "规则文件", "desc": "上传视频后导入剪辑点 JSON"},
            {"id": "ai", "label": "AI分析", "desc": "视觉通读连贯排片"},
        ],
        "quality_presets": QUALITY_PRESETS,
        "pipelines": ["rules", "agent", "hybrid", "plan_file"],
        "agent_llm_ready": agent_ready,
        "jobs": list_jobs(limit=12),
    }
    return out


def list_jobs(limit: int = 30) -> list[dict[str, Any]]:
    _ensure_tables()
    rows = fetchall("SELECT * FROM ph_jobs ORDER BY id DESC LIMIT %s", (max(1, min(int(limit), 100)),)) or []
    return [_row_to_job(r) for r in rows]


def get_job(job_id: str) -> dict[str, Any]:
    _ensure_tables()
    row = fetchone("SELECT * FROM ph_jobs WHERE job_id=%s", (job_id,))
    if not row:
        raise RuntimeError(f"任务不存在: {job_id}")
    return _row_to_job(row)


def _update_job(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    cols = []
    vals: list[Any] = []
    for k, v in fields.items():
        cols.append(f"{k}=%s")
        vals.append(v)
    cols.append("updated_at=%s")
    vals.append(_now())
    vals.append(job_id)
    execute(f"UPDATE ph_jobs SET {', '.join(cols)} WHERE job_id=%s", tuple(vals))


async def _save_upload(upload: Any, dest: Path, *, limit_mb: int) -> int:
    size = 0
    limit = max(1, int(limit_mb)) * 1024 * 1024
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with dest.open("wb") as out:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise RuntimeError(f"单文件超过上限 {limit // (1024 * 1024)} MB")
                out.write(chunk)
    finally:
        try:
            await upload.close()
        except Exception:  # noqa: BLE001
            pass
    return size


async def create_job_from_upload(
    upload: Any,
    *,
    title: str = "",
    target_duration: float = 30,
    width: int = 1080,
    height: int = 1920,
    title_text: str = "",
    auto_confirm: bool = False,
    use_asr: bool | None = None,
    use_scene: bool | None = None,
    use_vision: bool | None = None,
    quality: str = "standard",
    pipeline: str = "rules",
    route: str = "",
    user_brief: str = "",
    bgm: Any = None,
    bgm_volume: float = 0.35,
) -> dict[str, Any]:
    _ensure_tables()
    ensure_dirs()
    filename = getattr(upload, "filename", None) or "upload.mp4"
    safe = _safe_name(filename)
    suffix = Path(safe).suffix.lower()
    if suffix not in VIDEO_EXTS:
        raise RuntimeError(f"不支持的视频格式: {suffix}")

    job_id = uuid.uuid4().hex[:16]
    dest_dir = uploads_root() / job_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe
    try:
        size = await _save_upload(
            upload,
            dest,
            limit_mb=int(os.environ.get("PROMO_HIGHLIGHT_MAX_UPLOAD_MB") or "4096"),
        )
    except Exception:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    if size <= 0:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise RuntimeError("上传文件为空")

    bgm_path = ""
    bgm_name = ""
    if bgm is not None and getattr(bgm, "filename", None):
        bsafe = _safe_name(getattr(bgm, "filename", None) or "bgm.mp3")
        bsuffix = Path(bsafe).suffix.lower()
        if bsuffix not in AUDIO_EXTS:
            shutil.rmtree(dest_dir, ignore_errors=True)
            raise RuntimeError(f"不支持的 BGM 格式: {bsuffix}")
        bdest = dest_dir / f"bgm{bsuffix}"
        bsize = await _save_upload(bgm, bdest, limit_mb=128)
        if bsize <= 0:
            shutil.rmtree(dest_dir, ignore_errors=True)
            raise RuntimeError("BGM 文件为空")
        bgm_path = str(bdest.resolve())
        bgm_name = bsafe

    job_title = (title or "").strip() or f"宣传片 {datetime.now().strftime('%m-%d %H:%M')}"
    td = max(8.0, min(float(target_duration or 30), 180.0))
    w = int(width or 1080)
    h = int(height or 1920)

    route_key = (route or "").strip().lower()
    if route_key in ROUTE_PRESETS:
        rp = ROUTE_PRESETS[route_key]
        q = str(rp["quality"])
        pipe = str(rp["pipeline"])
    else:
        q = (quality or "standard").strip().lower()
        if q not in QUALITY_PRESETS:
            q = "standard"
        pipe = (pipeline or "rules").strip().lower()
        if pipe not in {"rules", "agent", "hybrid", "plan_file"}:
            pipe = "rules"
        route_key = "ai" if q == "readthrough" else ("plan_file" if pipe == "plan_file" else "rules")

    flags = resolve_quality_preset(q)
    if flags.get("use_readthrough"):
        pipe = "rules"
        vis = vision_available()
        if not vis.get("ok"):
            raise RuntimeError(vis.get("error") or "AI 分析需要配置视觉中转站（宣传片设置 / 视频审核）")

    init_status = "pending_plan" if route_key == "plan_file" or pipe == "plan_file" else "uploaded"
    execute(
        """
        INSERT INTO ph_jobs (
          job_id, title, status, source_path, source_name, target_duration,
          width, height, title_text, highlights_json, analysis_json, created_at, updated_at
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'[]','{}',%s,%s)
        """,
        (
            job_id,
            job_title,
            init_status,
            str(dest.resolve()),
            safe,
            td,
            w,
            h,
            (title_text or "").strip()[:200],
            _now(),
            _now(),
        ),
    )
    _save_options(
        job_id,
        use_asr=bool(flags["use_asr"] if use_asr is None else use_asr),
        use_scene=bool(flags["use_scene"] if use_scene is None else use_scene),
        use_vision=bool(flags["use_vision"] if use_vision is None else use_vision),
        use_readthrough=bool(flags.get("use_readthrough")),
        quality=q,
        pipeline=pipe if route_key != "plan_file" else "plan_file",
        route=route_key,
        user_brief=(user_brief or "").strip()[:500],
        bgm_path=bgm_path,
        bgm_name=bgm_name,
        bgm_volume=max(0.05, min(float(bgm_volume or 0.35), 1.0)),
        status=init_status,
        source=str(dest),
    )

    if init_status == "pending_plan":
        return get_job(job_id)

    # Agent 轨默认不自动导出
    do_auto = bool(auto_confirm) and pipe == "rules" and route_key == "rules"
    threading.Thread(
        target=_analyze_job_thread,
        args=(job_id, do_auto),
        daemon=True,
    ).start()
    return get_job(job_id)


def _parse_clock_to_sec(token: str) -> float | None:
    """支持 12.5 / 1:05 / 01:05.2 / 00:01:05,200 / 00:01:05.200"""
    text = (token or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        if ":" not in text:
            return float(text)
        parts = text.split(":")
        if len(parts) == 2:
            m, s = parts
            return int(m) * 60 + float(s)
        if len(parts) == 3:
            h, m, s = parts
            return int(h) * 3600 + int(m) * 60 + float(s)
    except (TypeError, ValueError):
        return None
    return None


def _clip_entry(start: float, end: float, *, reason: str = "", caption: str = "", score: float = 0.8) -> dict[str, Any] | None:
    if end <= start:
        return None
    return {
        "start": round(max(0.0, start), 2),
        "end": round(end, 2),
        "score": float(score or 0.8),
        "reason": (reason or "规则文件")[:120],
        "caption": (caption or "")[:120],
        "role": "clip",
    }


def _parse_plan_text_lines(text: str) -> list[dict[str, Any]]:
    """纯文本 / CSV：每行一段。

    支持：
    - 12.5,18,开场
    - 12.5\\t18\\t开场
    - 12.5-18 开场
    - 12.5 18 开场
    - 1:05-1:20 高潮
    - 00:01:05,000 --> 00:01:20,000（SRT/VTT 时间行）
    """
    out: list[dict[str, Any]] = []
    # SRT/VTT 时间轴
    arrow_re = re.compile(
        r"(?P<a>\d{1,2}:\d{2}(?::\d{2})?[.,]\d{1,3}|\d+(?:\.\d+)?)\s*-->\s*"
        r"(?P<b>\d{1,2}:\d{2}(?::\d{2})?[.,]\d{1,3}|\d+(?:\.\d+)?)"
    )
    range_re = re.compile(
        r"^\s*(?P<a>\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?|\d+(?:\.\d+)?)\s*[-–—~～]\s*"
        r"(?P<b>\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?|\d+(?:\.\d+)?)\s*(?P<rest>.*)$"
    )
    space_re = re.compile(
        r"^\s*(?P<a>\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?|\d+(?:\.\d+)?)\s+"
        r"(?P<b>\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?|\d+(?:\.\d+)?)\s*(?P<rest>.*)$"
    )

    lines = [ln.strip() for ln in (text or "").splitlines()]
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if line.isdigit():  # SRT index
            continue
        if line.upper().startswith("WEBVTT"):
            continue

        m = arrow_re.search(line)
        if m:
            start = _parse_clock_to_sec(m.group("a").replace(",", "."))
            end = _parse_clock_to_sec(m.group("b").replace(",", "."))
            caption_parts: list[str] = []
            while i < len(lines) and lines[i] and not arrow_re.search(lines[i]) and not lines[i].isdigit():
                caption_parts.append(lines[i])
                i += 1
            reason = " ".join(caption_parts).strip()
            entry = _clip_entry(float(start or 0), float(end or 0), reason=reason or "字幕轨", caption=reason)
            if entry:
                out.append(entry)
            continue

        # CSV / TSV
        if "," in line or "\t" in line:
            sep = "\t" if "\t" in line else ","
            cols = [c.strip().strip('"') for c in line.split(sep)]
            if cols and cols[0].lower() in {"start", "in", "begin", "开始"}:
                continue
            if len(cols) >= 2:
                start = _parse_clock_to_sec(cols[0])
                end = _parse_clock_to_sec(cols[1])
                reason = cols[2] if len(cols) >= 3 else ""
                entry = _clip_entry(float(start or -1), float(end or -1), reason=reason)
                if entry:
                    out.append(entry)
                    continue

        m = range_re.match(line) or space_re.match(line)
        if m:
            start = _parse_clock_to_sec(m.group("a"))
            end = _parse_clock_to_sec(m.group("b"))
            reason = (m.group("rest") or "").strip()
            entry = _clip_entry(float(start or -1), float(end or -1), reason=reason)
            if entry:
                out.append(entry)
    return out


def _parse_plan_file_payload(raw: Any, *, filename: str = "") -> list[dict[str, Any]]:
    """解析规则文件：JSON / CSV / 纯文本 / SRT / VTT。"""
    name = (filename or "").lower()

    if isinstance(raw, (dict, list)):
        data = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise RuntimeError("规则文件为空")
        # 优先按扩展名；否则尝试 JSON，再回落文本
        looks_json = text[:1] in "[{" or name.endswith(".json")
        if looks_json:
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                if name.endswith(".json"):
                    raise RuntimeError("规则 JSON 解析失败") from None
                data = None
                text_clips = _parse_plan_text_lines(text)
                if text_clips:
                    return text_clips
                raise RuntimeError("无法解析规则文件，请用 JSON / CSV / 文本时间段 / SRT") from None
        else:
            text_clips = _parse_plan_text_lines(text)
            if text_clips:
                return text_clips
            # 文本失败再试 JSON
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    "无法解析规则文件。支持：JSON、CSV、`12.5-18 说明`、SRT/VTT"
                ) from exc
    else:
        raise RuntimeError("规则文件内容无效")

    clips: list[Any]
    if isinstance(data, list):
        clips = data
    elif isinstance(data, dict):
        clips = data.get("clips") or data.get("highlights") or data.get("segments") or []
        if not isinstance(clips, list):
            raise RuntimeError("规则文件 clips/highlights 须为数组")
    else:
        raise RuntimeError("规则文件须为 JSON 对象/数组，或文本时间段")

    out: list[dict[str, Any]] = []
    for item in clips:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            start = _parse_clock_to_sec(str(item[0]))
            end = _parse_clock_to_sec(str(item[1]))
            reason = str(item[2]) if len(item) >= 3 else ""
            entry = _clip_entry(float(start or -1), float(end or -1), reason=reason)
            if entry:
                out.append(entry)
            continue
        if not isinstance(item, dict):
            continue
        start = item.get("start", item.get("in"))
        end = item.get("end", item.get("out"))
        if isinstance(start, str):
            start = _parse_clock_to_sec(start)
        if isinstance(end, str):
            end = _parse_clock_to_sec(end)
        entry = _clip_entry(
            float(start or -1),
            float(end or -1),
            reason=str(item.get("reason") or item.get("why") or "规则文件"),
            caption=str(item.get("caption") or ""),
            score=float(item.get("score") or 0.8),
        )
        if entry:
            role = str(item.get("role") or "clip")[:20]
            entry["role"] = role
            out.append(entry)

    if not out:
        raise RuntimeError("规则文件中没有有效片段（需要起止时间）")
    return sorted(out, key=lambda s: s["start"])


def apply_plan_file(
    job_id: str,
    raw: Any,
    *,
    title_text: str | None = None,
    filename: str = "",
) -> dict[str, Any]:
    """导入规则文件剪辑点 → pending_confirm。"""
    job = get_job(job_id)
    if job["status"] in {"rendering", "success"}:
        raise RuntimeError("当前状态不可导入规则文件")
    highlights = _parse_plan_file_payload(raw, filename=filename)
    target = float(job.get("target_duration") or 30)
    fitted = fit_highlights_to_target(highlights, target_sec=target)
    fields: dict[str, Any] = {
        "status": "pending_confirm",
        "highlights_json": json.dumps(fitted, ensure_ascii=False),
        "error_summary": "",
        "analysis_json": json.dumps(
            {
                "method": "plan_file",
                "methods": ["plan_file"],
                "source_name": filename or "",
                "packed_duration": round(
                    sum(max(0.0, float(s["end"]) - float(s["start"])) for s in fitted),
                    2,
                ),
            },
            ensure_ascii=False,
        ),
    }
    if title_text is not None and str(title_text).strip():
        fields["title_text"] = str(title_text).strip()[:200]
    elif isinstance(raw, dict) and raw.get("title_text"):
        fields["title_text"] = str(raw.get("title_text") or "")[:200]
    _update_job(job_id, **fields)
    write_json(
        jobs_root() / f"{job_id}.plan_file.json",
        {"highlights": fitted, "filename": filename, "raw_preview": str(raw)[:2000]},
    )
    _save_options(job_id, route="plan_file", pipeline="plan_file")
    return get_job(job_id)


async def attach_bgm(job_id: str, upload: Any, *, volume: float | None = None) -> dict[str, Any]:
    job = get_job(job_id)
    if job["status"] in {"rendering"}:
        raise RuntimeError("渲染中不可更换 BGM")
    filename = getattr(upload, "filename", None) or "bgm.mp3"
    safe = _safe_name(filename)
    suffix = Path(safe).suffix.lower()
    if suffix not in AUDIO_EXTS:
        raise RuntimeError(f"不支持的 BGM 格式: {suffix}")
    row = fetchone("SELECT source_path FROM ph_jobs WHERE job_id=%s", (job_id,))
    if not row:
        raise RuntimeError(f"任务不存在: {job_id}")
    src = Path(str(row.get("source_path") or ""))
    dest_dir = src.parent if src.parent.name == job_id else (uploads_root() / job_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"bgm{suffix}"
    size = await _save_upload(upload, dest, limit_mb=128)
    if size <= 0:
        raise RuntimeError("BGM 文件为空")
    patch: dict[str, Any] = {"bgm_path": str(dest.resolve()), "bgm_name": safe}
    if volume is not None:
        patch["bgm_volume"] = max(0.05, min(float(volume), 1.0))
    _save_options(job_id, **patch)
    return get_job(job_id)


def reanalyze_job(
    job_id: str,
    *,
    use_asr: bool | None = None,
    use_scene: bool | None = None,
    use_vision: bool | None = None,
) -> dict[str, Any]:
    job = get_job(job_id)
    if job["status"] in {"rendering"}:
        raise RuntimeError("渲染中不可重新分析")
    opts = _load_options(job_id)
    patch: dict[str, Any] = {}
    if use_asr is not None:
        patch["use_asr"] = bool(use_asr)
    if use_scene is not None:
        patch["use_scene"] = bool(use_scene)
    if use_vision is not None:
        patch["use_vision"] = bool(use_vision)
    if patch:
        _save_options(job_id, **patch)
    with _job_lock:
        _running.discard(job_id)
        _orphan_kicked.discard(job_id)
    _update_job(job_id, status="uploaded", error_summary="", highlights_json="[]")
    threading.Thread(target=_analyze_job_thread, args=(job_id, False), daemon=True).start()
    return get_job(job_id)


def _analyze_job_thread(job_id: str, auto_confirm: bool = False) -> None:
    with _job_lock:
        if job_id in _running:
            return
        _running.add(job_id)
        _orphan_kicked.discard(job_id)
    try:
        _update_job(job_id, status="analyzing", error_summary="")
        row = fetchone("SELECT * FROM ph_jobs WHERE job_id=%s", (job_id,))
        if not row:
            return
        path = Path(str(row.get("source_path") or ""))
        if not path.is_file():
            raise RuntimeError("源视频文件缺失")
        target = float(row.get("target_duration") or 30)
        opts = _load_options(job_id)
        # 先写时长，避免 UI 一直显示 00:00
        try:
            ffdir = resolve_ffmpeg_dir("")
            if ffdir:
                dur0 = float(ve.probe_duration(path, ffdir) or 0)
                if dur0 > 0:
                    _update_job(
                        job_id,
                        duration_sec=dur0,
                        analysis_json=json.dumps({"progress": "probing", "duration": dur0}, ensure_ascii=False),
                    )
        except Exception:  # noqa: BLE001
            pass
        logger.info("promo-highlight analyze start job=%s path=%s", job_id, path.name)
        result = analyze_highlights(
            path,
            target_duration=target,
            use_asr=bool(opts.get("use_asr", True)),
            use_scene=bool(opts.get("use_scene", True)),
        )
        methods = list(result.get("methods") or [])
        if opts.get("use_readthrough"):
            _update_job(
                job_id,
                analysis_json=json.dumps(
                    {"progress": "readthrough", "duration": result.get("duration"), "methods": methods},
                    ensure_ascii=False,
                ),
            )
            rt = run_readthrough(
                path,
                duration=float(result.get("duration") or target),
                target_duration=target,
                scene_cuts=list(result.get("scene_cuts") or []),
                user_brief=str(opts.get("user_brief") or ""),
            )
            result["readthrough"] = {
                "ok": bool(rt.get("ok")),
                "model": rt.get("model"),
                "sample_count": rt.get("sample_count"),
                "scored": rt.get("scored"),
                "planner": rt.get("planner"),
                "goal": rt.get("goal"),
                "error": rt.get("error"),
                "samples": (rt.get("samples") or [])[:40],
            }
            if rt.get("ok") and rt.get("highlights"):
                methods.append("vision_readthrough")
                if rt.get("planner") == "agent_llm":
                    methods.append("readthrough_llm_plan")
                result["candidates"] = list(rt.get("candidates") or [])
                result["highlights"] = list(rt.get("highlights") or [])
                if rt.get("title_text") and not (row.get("title_text") or "").strip():
                    _update_job(job_id, title_text=str(rt.get("title_text") or "")[:200])
            else:
                err = rt.get("error") or "通读未产出可用片段"
                logger.warning("promo-highlight readthrough weak job=%s err=%s", job_id, err)
                # 回退：保留规则分析高光，并标记
                result["readthrough"]["fallback"] = "rules"
                methods.append("readthrough_fallback_rules")
            result["methods"] = methods
            result["method"] = "+".join(methods) if methods else result.get("method")
        elif opts.get("use_vision"):
            candidates = list(result.get("candidates") or [])
            vision_res = score_candidates(path, candidates, max_items=8)
            result["vision"] = {
                "ok": bool(vision_res.get("ok")),
                "model": vision_res.get("model"),
                "scored": vision_res.get("scored") or 0,
                "error": vision_res.get("error"),
            }
            if vision_res.get("ok") and int(vision_res.get("scored") or 0) > 0:
                methods.append("vision_llm")
                result["candidates"] = candidates
                result["highlights"] = pack_promo_highlights(
                    candidates,
                    target_sec=max(8.0, min(target, float(result.get("duration") or target))),
                    source_duration=float(result.get("duration") or target),
                )
            elif vision_res.get("error"):
                logger.warning("promo-highlight vision skipped job=%s err=%s", job_id, vision_res.get("error"))
            result["methods"] = methods
            result["method"] = "+".join(methods) if methods else result.get("method")
        highlights = fit_highlights_to_target(
            list(result.get("highlights") or []),
            target_sec=max(8.0, min(target, float(result.get("duration") or target))),
        )
        result["highlights"] = highlights
        result["packed_duration"] = round(
            sum(max(0.0, float(s.get("end") or 0) - float(s.get("start") or 0)) for s in highlights),
            2,
        )
        result["target_duration"] = target
        pipe = str(opts.get("pipeline") or "rules")
        brief = build_video_brief(
            result,
            job_id=job_id,
            title=str(row.get("title") or ""),
            target_duration=target,
            user_brief=str(opts.get("user_brief") or ""),
            width=int(row.get("width") or 1080),
            height=int(row.get("height") or 1920),
        )
        write_json(jobs_root() / f"{job_id}.brief.json", brief)
        result["brief_ready"] = True

        # agent：规则候选保留，但等 Agent 排片；hybrid/rules：直接待确认
        status = "pending_agent" if pipe == "agent" else "pending_confirm"
        _update_job(
            job_id,
            status=status,
            duration_sec=float(result.get("duration") or 0),
            highlights_json=json.dumps(highlights, ensure_ascii=False),
            analysis_json=json.dumps(result, ensure_ascii=False),
        )
        write_json(jobs_root() / f"{job_id}.analysis.json", result)
        logger.info(
            "promo-highlight analyze done job=%s status=%s clips=%s packed=%s",
            job_id,
            status,
            len(highlights),
            result.get("packed_duration"),
        )
        if auto_confirm and pipe == "rules":
            confirm_and_render(job_id, highlights=highlights)
        elif pipe == "agent":
            # 自动尝试 LLM 排片；失败则留在 pending_agent 供手动/聊天 Agent
            try:
                suggest_agent_plan(job_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("promo-highlight auto agent plan skipped job=%s err=%s", job_id, exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("promo-highlight analyze failed job=%s", job_id)
        _update_job(job_id, status="failed", error_summary=str(exc)[:500])
    finally:
        with _job_lock:
            _running.discard(job_id)
            _orphan_kicked.discard(job_id)


def get_brief(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    p = jobs_root() / f"{job_id}.brief.json"
    if p.is_file():
        try:
            brief = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(brief, dict):
                brief["ok"] = True
                brief["status"] = job.get("status")
                return brief
        except Exception:  # noqa: BLE001
            pass
    analysis = job.get("analysis") if isinstance(job.get("analysis"), dict) else {}
    if not analysis:
        raise RuntimeError("任务尚未完成预分析，暂无 Video Brief")
    opts = _load_options(job_id)
    brief = build_video_brief(
        analysis,
        job_id=job_id,
        title=str(job.get("title") or ""),
        target_duration=float(job.get("target_duration") or 30),
        user_brief=str(opts.get("user_brief") or ""),
        width=int(job.get("width") or 1080),
        height=int(job.get("height") or 1920),
    )
    brief["ok"] = True
    brief["status"] = job.get("status")
    write_json(p, brief)
    return brief


def apply_plan(job_id: str, plan: dict[str, Any]) -> dict[str, Any]:
    job = get_job(job_id)
    if job["status"] in {"rendering"}:
        raise RuntimeError("渲染中不可改方案")
    analysis = job.get("analysis") if isinstance(job.get("analysis"), dict) else {}
    applied = apply_edit_plan(
        plan,
        duration=float(job.get("duration_sec") or analysis.get("duration") or 0),
        target_duration=float(job.get("target_duration") or 30),
        candidates=list(analysis.get("candidates") or []),
    )
    fields: dict[str, Any] = {
        "status": "pending_confirm",
        "highlights_json": json.dumps(applied["highlights"], ensure_ascii=False),
        "error_summary": "",
    }
    if applied.get("title_text"):
        fields["title_text"] = applied["title_text"]
    _update_job(job_id, **fields)
    write_json(jobs_root() / f"{job_id}.plan.json", {"plan": plan, "applied": applied})
    out = get_job(job_id)
    out["plan_meta"] = {
        "goal": applied.get("goal"),
        "packed_duration": applied.get("packed_duration"),
        "soft_budget": applied.get("soft_budget"),
    }
    return out


def suggest_agent_plan(job_id: str) -> dict[str, Any]:
    brief = get_brief(job_id)
    applied = suggest_plan_with_llm(brief)
    plan = applied.get("raw_plan") or {}
    return apply_plan(job_id, plan)


def update_highlights(job_id: str, highlights: list[dict[str, Any]]) -> dict[str, Any]:
    job = get_job(job_id)
    if job["status"] not in {"pending_confirm", "pending_agent", "analyzing", "uploaded"}:
        raise RuntimeError(f"当前状态不可编辑片段: {job['status']}")
    cleaned: list[dict[str, Any]] = []
    dur = float(job.get("duration_sec") or 0) or 1e9
    for item in highlights or []:
        if not isinstance(item, dict):
            continue
        start = max(0.0, float(item.get("start") or 0))
        end = max(start + 0.2, float(item.get("end") or 0))
        end = min(end, dur) if dur < 1e8 else end
        entry: dict[str, Any] = {
            "start": round(start, 2),
            "end": round(end, 2),
            "score": float(item.get("score") or 0),
            "reason": str(item.get("reason") or "")[:120],
            "caption": str(item.get("caption") or "")[:120],
        }
        if item.get("vision_score") is not None:
            entry["vision_score"] = int(item.get("vision_score") or 0)
        if item.get("vision_reason"):
            entry["vision_reason"] = str(item.get("vision_reason") or "")[:40]
        cleaned.append(entry)
    if not cleaned:
        raise RuntimeError("至少保留一个高光片段")
    cleaned = sorted(cleaned, key=lambda s: s["start"])
    _update_job(
        job_id,
        status="pending_confirm",
        highlights_json=json.dumps(cleaned, ensure_ascii=False),
    )
    return get_job(job_id)


def confirm_and_render(job_id: str, *, highlights: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    job = get_job(job_id)
    if job["status"] in {"rendering", "success"}:
        return job
    if job["status"] == "failed" and not (highlights or job.get("highlights")):
        raise RuntimeError("任务已失败，请重新上传")
    if job["status"] == "pending_plan":
        raise RuntimeError("请先上传规则文件")
    if job["status"] == "pending_agent" and highlights is None:
        raise RuntimeError("请先完成 Agent 排片（apply_plan / 生成方案）")
    segs = highlights if highlights is not None else (job.get("highlights") or [])
    if highlights is not None:
        job = update_highlights(job_id, segs)
        segs = job.get("highlights") or []
    if not segs:
        raise RuntimeError("没有可导出的高光片段")

    target = float(job.get("target_duration") or 30)
    fitted = fit_highlights_to_target(list(segs), target_sec=target)
    if not fitted:
        raise RuntimeError("裁切到目标时长后无有效片段")
    _update_job(
        job_id,
        status="rendering",
        error_summary="",
        highlights_json=json.dumps(fitted, ensure_ascii=False),
    )
    threading.Thread(target=_render_job_thread, args=(job_id,), daemon=True).start()
    return get_job(job_id)


def _render_job_thread(job_id: str) -> None:
    with _job_lock:
        _running.add(job_id)
    try:
        row = fetchone("SELECT * FROM ph_jobs WHERE job_id=%s", (job_id,))
        if not row:
            return
        path = Path(str(row.get("source_path") or ""))
        if not path.is_file():
            raise RuntimeError("源视频文件缺失")
        highlights = _parse_json(row.get("highlights_json"), [])
        if not isinstance(highlights, list) or not highlights:
            raise RuntimeError("高光片段为空")
        target = float(row.get("target_duration") or 30)
        highlights = fit_highlights_to_target(highlights, target_sec=target)
        if not highlights:
            raise RuntimeError("裁切到目标时长后无有效片段")

        title = str(row.get("title") or "宣传片")
        w = int(row.get("width") or 1080)
        h = int(row.get("height") or 1920)
        title_text = str(row.get("title_text") or "").strip()

        project = ve.create_project(title=title, width=w, height=h, fps=25)
        project_id = str(project.get("project_id") or "")
        asset = ve.register_file_asset(path, project_id=project_id, filename=str(row.get("source_name") or path.name))
        asset_id = str(asset.get("asset_id") or "")

        video_track = []
        text_track = []
        cursor = 0.0
        for seg in highlights:
            if not isinstance(seg, dict):
                continue
            tin = float(seg.get("start") or 0)
            tout = float(seg.get("end") or 0)
            if tout <= tin:
                continue
            span = tout - tin
            video_track.append({"asset_id": asset_id, "in": tin, "out": tout})
            caption = str(seg.get("caption") or "").strip()
            if caption:
                text_track.append(
                    {
                        "text": caption[:70],
                        "start": round(cursor, 2),
                        "end": round(cursor + min(2.8, max(1.2, span * 0.7)), 2),
                        "x": 0.5,
                        "y": 0.82,
                    }
                )
            cursor += span
        if not video_track:
            raise RuntimeError("有效视频轨为空")
        # 最终成片时长应 ≈ cursor，且 ≤ target
        if cursor > target + 0.15:
            logger.warning(
                "promo-highlight render duration overrun job=%s cursor=%.2f target=%.2f",
                job_id,
                cursor,
                target,
            )

        if title_text:
            text_track.insert(0, {"text": title_text[:80], "start": 0.0, "end": 3.0, "x": 0.5, "y": 0.18})
        text_track = text_track[:20]

        audio_track: list[dict[str, Any]] = []
        opts = _load_options(job_id)
        bgm_path = Path(str(opts.get("bgm_path") or ""))
        if bgm_path.is_file():
            bgm_asset = ve.register_file_asset(
                bgm_path,
                project_id=project_id,
                filename=str(opts.get("bgm_name") or bgm_path.name),
                kind_hint="audio",
            )
            bgm_id = str(bgm_asset.get("asset_id") or "")
            ffdir = resolve_ffmpeg_dir("")
            bgm_dur = float(ve.probe_duration(bgm_path, ffdir) if ffdir else 0) or cursor
            use_out = min(bgm_dur, max(cursor, 1.0))
            audio_track.append(
                {
                    "asset_id": bgm_id,
                    "in": 0.0,
                    "out": round(use_out, 2),
                    "volume": float(opts.get("bgm_volume") or 0.35),
                }
            )

        ve.set_timeline(
            project_id,
            {
                "fps": 25,
                "width": w,
                "height": h,
                "video_track": video_track,
                "audio_track": audio_track,
                "text_track": text_track,
            },
        )
        render = ve.start_render(project_id)
        export_job_id = str(render.get("job_id") or "")
        _update_job(
            job_id,
            project_id=project_id,
            asset_id=asset_id,
            export_job_id=export_job_id,
        )

        export_path = ""
        for _ in range(900):
            time.sleep(1.2)
            ej = ve.get_job(export_job_id)
            st = str(ej.get("status") or "")
            if st == "success":
                export_path = str(ej.get("export_path") or "")
                break
            if st == "failed":
                raise RuntimeError(ej.get("error_summary") or "剪辑导出失败")
        else:
            raise RuntimeError("剪辑导出超时")

        # 复制一份到自动化资源目录，便于资源中心归档
        if export_path and Path(export_path).is_file():
            day = datetime.now().strftime("%Y-%m-%d")
            out_dir = exports_link_root() / day
            out_dir.mkdir(parents=True, exist_ok=True)
            linked = out_dir / f"{job_id}.mp4"
            try:
                shutil.copy2(export_path, linked)
                export_path = str(linked.resolve())
            except Exception:  # noqa: BLE001
                pass

        _update_job(job_id, status="success", export_path=export_path, error_summary="")
        write_json(
            jobs_root() / f"{job_id}.done.json",
            {"job_id": job_id, "project_id": project_id, "export_job_id": export_job_id, "export_path": export_path},
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("promo-highlight render failed job=%s", job_id)
        _update_job(job_id, status="failed", error_summary=str(exc)[:500])
    finally:
        with _job_lock:
            _running.discard(job_id)


def delete_job(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    if job["status"] == "rendering":
        raise RuntimeError("渲染中不可删除")
    row = fetchone("SELECT source_path FROM ph_jobs WHERE job_id=%s", (job_id,))
    execute("DELETE FROM ph_jobs WHERE job_id=%s", (job_id,))
    if row:
        src = Path(str(row.get("source_path") or ""))
        if src.parent.is_dir() and src.parent.name == job_id:
            shutil.rmtree(src.parent, ignore_errors=True)
    for name in (
        f"{job_id}.json",
        f"{job_id}.analysis.json",
        f"{job_id}.brief.json",
        f"{job_id}.plan.json",
        f"{job_id}.done.json",
    ):
        p = jobs_root() / name
        if p.is_file():
            try:
                p.unlink()
            except Exception:  # noqa: BLE001
                pass
    return {"ok": True, "job_id": job_id}
