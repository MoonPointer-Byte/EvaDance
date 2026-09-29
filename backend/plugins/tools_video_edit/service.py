"""内嵌式视频剪辑：Project JSON + 服务端 ffmpeg 渲染。"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.db import execute, fetchall, fetchone
from backend.plugins.tools_video_review.service import resolve_ffmpeg_dir
from backend.services.module_settings import module_data_dir, write_json
from drama_runtime.slicer.process_control import (
    MediaExecutionCancelled,
    cleanup_orphan_media_processes,
    media_execution_context,
    run_media_process,
)

logger = logging.getLogger(__name__)

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}

DEFAULT_PROJECT = {
    "fps": 25,
    "width": 1080,
    "height": 1920,
    "video_track": [],
    "audio_track": [],
    "text_track": [],
}

# 片段过渡：
# - transition / transition_dur：本段「开头」（进入本段；首段淡入，其后与上一段 xfade）
# - outro / outro_dur：本段「结尾」（非末段优先作为接到下一段的 xfade；末段淡出到黑/白）
TRANSITION_TYPES = {
    "none",
    "fade",
    "dissolve",
    "wipeleft",
    "wiperight",
    "wipeup",
    "wipedown",
    "slideleft",
    "slideright",
    "circleopen",
    "pixelize",
    "fadeblack",
    "fadewhite",
    "distance",
    "hblur",
}

# 内置配乐（启动时用 ffmpeg 生成简易免版权床，写入 stock_bgm/）
STOCK_BGM_DEFS: list[dict[str, Any]] = [
    {
        "id": "stock_warm",
        "title": "温馨钢琴",
        "mood": "warm",
        "duration": 45.0,
        "freqs": (261.63, 329.63, 392.00, 523.25),
    },
    {
        "id": "stock_upbeat",
        "title": "轻快节奏",
        "mood": "upbeat",
        "duration": 40.0,
        "freqs": (196.00, 246.94, 293.66, 392.00),
    },
    {
        "id": "stock_cinematic",
        "title": "电影氛围",
        "mood": "cinematic",
        "duration": 50.0,
        "freqs": (110.00, 164.81, 220.00, 329.63),
    },
    {
        "id": "stock_tech",
        "title": "科技脉冲",
        "mood": "tech",
        "duration": 42.0,
        "freqs": (174.61, 220.00, 277.18, 349.23),
    },
    {
        "id": "stock_soft",
        "title": "柔和氛围",
        "mood": "soft",
        "duration": 48.0,
        "freqs": (146.83, 220.00, 293.66, 440.00),
    },
]

_job_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def max_concurrent_jobs() -> int:
    raw = (os.environ.get("VIDEO_EDIT_MAX_CONCURRENT") or "2").strip()
    try:
        n = int(raw)
    except ValueError:
        n = 2
    return max(1, min(n, 16))


def video_edit_execution_timeout_sec() -> float:
    """One render job deadline; individual ffmpeg calls share this budget."""
    try:
        value = float(os.environ.get("VIDEO_EDIT_EXECUTION_TIMEOUT_SEC", "14400"))
    except ValueError:
        value = 14400.0
    return value if value > 0 else 14400.0


def runner_termination_grace_sec() -> float:
    try:
        value = float(os.environ.get("VIDEO_RUNNER_TERMINATION_GRACE_SEC", "15"))
    except ValueError:
        value = 15.0
    return value if value > 0 else 15.0


def runner_registry_dir() -> Path:
    return module_data_dir("tools", "video-edit", "runner-processes")


def uploads_root() -> Path:
    return module_data_dir("tools", "video-edit", "uploads")


def projects_root() -> Path:
    return module_data_dir("tools", "video-edit", "projects")


def exports_root() -> Path:
    return module_data_dir("tools", "video-edit", "exports")


def work_root() -> Path:
    return module_data_dir("tools", "video-edit", "work")


def thumbs_root() -> Path:
    return module_data_dir("tools", "video-edit", "thumbs")


def stock_bgm_root() -> Path:
    return module_data_dir("tools", "video-edit", "stock_bgm")


def ensure_project_dirs() -> None:
    uploads_root()
    projects_root()
    exports_root()
    work_root()
    thumbs_root()
    stock_bgm_root()


def _normalize_transition(clip: dict[str, Any], *, index: int) -> tuple[str, float]:
    raw = str(clip.get("transition") or "none").strip().lower()
    if raw == "dissolve":
        raw = "fade"
    if raw not in TRANSITION_TYPES:
        raw = "none"
    try:
        dur = float(clip.get("transition_dur") if clip.get("transition_dur") is not None else 0)
    except (TypeError, ValueError):
        dur = 0.0
    dur = max(0.0, min(dur, 3.0))
    if index == 0 and raw not in {"fadeblack", "fadewhite", "fade", "none"}:
        # 首段仅允许淡入类；非法类型回退到 fade（勿强行改成 fadeblack，避免 UI 选不中）
        raw = "fade" if dur > 0 else "none"
    if dur < 0.05:
        return "none", 0.0
    if raw == "none":
        return "none", 0.0
    return raw, dur


def _normalize_outro(clip: dict[str, Any], *, is_last: bool) -> tuple[str, float]:
    raw = str(clip.get("outro") or "none").strip().lower()
    if raw == "dissolve":
        raw = "fade"
    if raw not in TRANSITION_TYPES:
        raw = "none"
    try:
        dur = float(clip.get("outro_dur") if clip.get("outro_dur") is not None else 0)
    except (TypeError, ValueError):
        dur = 0.0
    dur = max(0.0, min(dur, 3.0))
    if is_last and raw not in {"fadeblack", "fadewhite", "fade", "none"}:
        # 末段结尾仅允许淡出类
        raw = "fade" if dur > 0 else "none"
    if dur < 0.05:
        return "none", 0.0
    if raw == "none":
        return "none", 0.0
    return raw, dur


def _effective_junction(
    prev: dict[str, Any],
    cur: dict[str, Any],
    *,
    cur_index: int,
) -> tuple[str, float]:
    """接缝过渡：优先上一段结尾(outro)，否则本段开头(transition)。"""
    ot, od = _normalize_outro(prev, is_last=False)
    if ot != "none" and od > 0.05:
        return ot, od
    return _normalize_transition(cur, index=cur_index)


def ensure_stock_bgm(*, force: bool = False) -> list[dict[str, Any]]:
    """确保内置配乐文件与 ve_assets 记录存在；返回目录列表。"""
    ensure_project_dirs()
    _ensure_tables()
    ffdir = resolve_ffmpeg_dir("")
    items: list[dict[str, Any]] = []
    for defn in STOCK_BGM_DEFS:
        aid = str(defn["id"])
        title = str(defn["title"])
        dest = stock_bgm_root() / f"{aid}.m4a"
        filename = f"[内置]{title}.m4a"
        if force or not dest.is_file() or dest.stat().st_size < 1000:
            if not ffdir:
                logger.warning("video-edit: 无法生成内置配乐 %s（无 ffmpeg）", aid)
            else:
                try:
                    _generate_stock_bgm(ffdir, dest, defn)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("video-edit: 生成内置配乐失败 %s: %s", aid, exc)
        if not dest.is_file():
            continue
        duration = probe_duration(dest, ffdir) if ffdir else float(defn.get("duration") or 0)
        size = dest.stat().st_size
        row = fetchone("SELECT asset_id, path FROM ve_assets WHERE asset_id=%s", (aid,))
        if row:
            execute(
                "UPDATE ve_assets SET project_id='', kind='audio', filename=%s, path=%s, "
                "duration_sec=%s, size_bytes=%s WHERE asset_id=%s",
                (filename, str(dest.resolve()), duration, size, aid),
            )
        else:
            execute(
                """
                INSERT INTO ve_assets (asset_id, project_id, kind, filename, path, duration_sec, size_bytes, created_at)
                VALUES (%s, '', 'audio', %s, %s, %s, %s, %s)
                """,
                (aid, filename, str(dest.resolve()), duration, size, _now()),
            )
        items.append(
            {
                "asset_id": aid,
                "title": title,
                "mood": defn.get("mood"),
                "filename": filename,
                "duration_sec": duration,
                "size_bytes": size,
                "stock": True,
            }
        )
    return items


def _generate_stock_bgm(ffdir: str, dest: Path, defn: dict[str, Any]) -> None:
    """用多层正弦合成简易床音（免版权占位配乐）。"""
    ffmpeg = _ffmpeg_bin(ffdir)
    dur = float(defn.get("duration") or 40)
    freqs = list(defn.get("freqs") or (220.0, 330.0, 440.0))
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp.m4a")
    inputs: list[str] = []
    labels: list[str] = []
    for i, f in enumerate(freqs[:4]):
        inputs += ["-f", "lavfi", "-i", f"sine=frequency={float(f):.2f}:duration={dur:.2f}"]
        labels.append(f"[{i}:a]")
    n = len(labels)
    fade = min(2.0, dur / 6.0)
    fade_out_st = max(0.0, dur - fade)
    mix = "".join(labels) + f"amix=inputs={n}:duration=longest:normalize=0,volume=0.22"
    mix += f",afade=t=in:st=0:d={fade:.2f},afade=t=out:st={fade_out_st:.2f}:d={fade:.2f}"
    mix += ",aformat=sample_rates=44100:channel_layouts=stereo[aout]"
    cmd = [
        ffmpeg, "-y", *inputs,
        "-filter_complex", mix,
        "-map", "[aout]",
        "-c:a", "aac", "-b:a", "160k",
        str(tmp),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size < 500:
        tmp.unlink(missing_ok=True)
        err = (proc.stderr or proc.stdout or "").strip()[-300:]
        raise RuntimeError(err or f"exit {proc.returncode}")
    tmp.replace(dest)


def list_stock_bgm() -> list[dict[str, Any]]:
    return ensure_stock_bgm()


def _ensure_tables() -> None:
    ensure_project_dirs()
    execute(
        """
        CREATE TABLE IF NOT EXISTS ve_projects (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
          project_id VARCHAR(64) NOT NULL,
          title VARCHAR(255) NOT NULL DEFAULT '未命名工程',
          status VARCHAR(32) NOT NULL DEFAULT 'draft',
          project_json MEDIUMTEXT NOT NULL,
          created_at DATETIME NULL,
          updated_at DATETIME NULL,
          UNIQUE KEY uk_ve_projects_id (project_id),
          KEY idx_ve_projects_updated (updated_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    execute(
        """
        CREATE TABLE IF NOT EXISTS ve_assets (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
          asset_id VARCHAR(64) NOT NULL,
          project_id VARCHAR(64) NOT NULL DEFAULT '',
          kind VARCHAR(32) NOT NULL DEFAULT 'video',
          filename VARCHAR(512) NOT NULL DEFAULT '',
          path VARCHAR(1024) NOT NULL DEFAULT '',
          duration_sec DOUBLE NOT NULL DEFAULT 0,
          size_bytes BIGINT NOT NULL DEFAULT 0,
          created_at DATETIME NULL,
          UNIQUE KEY uk_ve_assets_id (asset_id),
          KEY idx_ve_assets_project (project_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    execute(
        """
        CREATE TABLE IF NOT EXISTS ve_jobs (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
          job_id VARCHAR(64) NOT NULL,
          project_id VARCHAR(64) NOT NULL,
          status VARCHAR(32) NOT NULL DEFAULT 'pending',
          export_path VARCHAR(1024) NOT NULL DEFAULT '',
          error_summary TEXT NULL,
          logs_json MEDIUMTEXT NULL,
          created_at DATETIME NULL,
          finished_at DATETIME NULL,
          UNIQUE KEY uk_ve_jobs_id (job_id),
          KEY idx_ve_jobs_project (project_id),
          KEY idx_ve_jobs_created (created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )


def _safe_name(name: str) -> str:
    text = re.sub(r"[^\w.\-一-龥]+", "_", (name or "file").strip())
    return (text[:180] or "file").strip("._") or "file"


def _proc_alive(proc: Any) -> bool:
    return proc is not None and proc.poll() is None


def _running_ids_unlocked() -> list[str]:
    out: list[str] = []
    for jid, info in list(_jobs.items()):
        proc = info.get("proc")
        if proc is None or _proc_alive(proc):
            out.append(jid)
        else:
            _jobs.pop(jid, None)
    return out


def list_running_job_ids() -> list[str]:
    with _job_lock:
        return list(_running_ids_unlocked())


def _default_project_body(title: str = "未命名工程") -> dict[str, Any]:
    body = dict(DEFAULT_PROJECT)
    body["title"] = title
    return body


def _parse_project(row: dict[str, Any]) -> dict[str, Any]:
    try:
        data = json.loads(row.get("project_json") or "{}")
    except Exception:  # noqa: BLE001
        data = _default_project_body(str(row.get("title") or "未命名工程"))
    if not isinstance(data, dict):
        data = _default_project_body()
    data.setdefault("fps", 25)
    data.setdefault("width", 1080)
    data.setdefault("height", 1920)
    data.setdefault("video_track", [])
    data.setdefault("audio_track", [])
    data.setdefault("text_track", [])
    data["project_id"] = row.get("project_id")
    data["title"] = row.get("title") or data.get("title") or "未命名工程"
    data["status"] = row.get("status") or "draft"
    return data


def _ffprobe_bin(ffdir: str) -> str:
    p = Path(ffdir) / "ffprobe"
    if p.is_file():
        return str(p)
    return shutil.which("ffprobe") or "ffprobe"


def _ffmpeg_bin(ffdir: str) -> str:
    p = Path(ffdir) / "ffmpeg"
    if p.is_file():
        return str(p)
    return shutil.which("ffmpeg") or "ffmpeg"


def probe_duration(path: Path, ffdir: str) -> float:
    try:
        cmd = [
            _ffprobe_bin(ffdir),
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ]
        out = subprocess.check_output(cmd, text=True, timeout=60).strip()
        return max(0.0, float(out or 0))
    except Exception:  # noqa: BLE001
        return 0.0


def probe_video_size(path: Path, ffdir: str) -> tuple[int, int, float]:
    """返回 (width, height, fps)；失败则 (0, 0, 0)。"""
    try:
        cmd = [
            _ffprobe_bin(ffdir),
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate,avg_frame_rate",
            "-of",
            "json",
            str(path),
        ]
        raw = subprocess.check_output(cmd, text=True, timeout=60)
        data = json.loads(raw or "{}")
        streams = data.get("streams") or []
        if not streams:
            return 0, 0, 0.0
        st = streams[0] if isinstance(streams[0], dict) else {}
        w = int(st.get("width") or 0)
        h = int(st.get("height") or 0)
        fps = 0.0
        for key in ("avg_frame_rate", "r_frame_rate"):
            rate = str(st.get(key) or "")
            if "/" in rate:
                a, b = rate.split("/", 1)
                try:
                    den = float(b)
                    if den > 0:
                        fps = float(a) / den
                        break
                except ValueError:
                    continue
            else:
                try:
                    fps = float(rate)
                    if fps > 0:
                        break
                except ValueError:
                    continue
        return max(0, w), max(0, h), max(0.0, fps)
    except Exception:  # noqa: BLE001
        return 0, 0, 0.0


def suggest_canvas_size(src_w: int, src_h: int) -> tuple[int, int]:
    """按原片比例建议工程画布；横屏偏 1920x1080，竖屏偏 1080x1920，方屏 1080x1080。"""
    w, h = int(src_w or 0), int(src_h or 0)
    if w <= 0 or h <= 0:
        return 1080, 1920
    ratio = w / h
    if abs(ratio - 1.0) < 0.08:
        return 1080, 1080
    if ratio > 1.0:
        # 横屏：贴合 16:9，否则等比缩到长边 1920
        if abs(ratio - 16 / 9) < 0.08:
            return 1920, 1080
        if abs(ratio - 4 / 3) < 0.08:
            return 1440, 1080
        scale = 1920 / max(w, h)
        return max(2, int(round(w * scale / 2) * 2)), max(2, int(round(h * scale / 2) * 2))
    # 竖屏
    if abs(ratio - 9 / 16) < 0.08:
        return 1080, 1920
    scale = 1920 / max(w, h)
    return max(2, int(round(w * scale / 2) * 2)), max(2, int(round(h * scale / 2) * 2))


def probe_has_audio(path: Path, ffdir: str) -> bool:
    try:
        cmd = [
            _ffprobe_bin(ffdir),
            "-v", "error",
            "-select_streams", "a:0",
            "-show_entries", "stream=codec_type",
            "-of", "csv=p=0",
            str(path),
        ]
        out = subprocess.check_output(cmd, text=True, timeout=60).strip()
        return "audio" in out.lower()
    except Exception:  # noqa: BLE001
        return False


def meta() -> dict[str, Any]:
    _ensure_tables()
    try:
        stock = ensure_stock_bgm()
    except Exception as exc:  # noqa: BLE001
        logger.warning("video-edit: 内置配乐初始化失败: %s", exc)
        stock = []
    ffdir = resolve_ffmpeg_dir("")
    if not ffdir:
        logger.error(
            "video-edit: 未找到可用 ffmpeg（请检查 vendor/ffmpeg/<arch>/ffmpeg 或系统 PATH / imageio-ffmpeg）"
        )
    else:
        bin_path = _ffmpeg_bin(ffdir)
        if not Path(bin_path).is_file() and not shutil.which(bin_path):
            logger.error("video-edit: ffmpeg 目录已解析为 %s，但可执行文件不可用: %s", ffdir, bin_path)
    running = list_running_job_ids()
    return {
        "ok": True,
        "feature": "video-edit",
        "ffmpeg_dir": ffdir,
        "ffmpeg_available": bool(ffdir),
        "running_count": len(running),
        "max_concurrent": max_concurrent_jobs(),
        "active_job_ids": running,
        "projects": list_projects(limit=20),
        "jobs": list_jobs(limit=20),
        "exports_root": str(exports_root()),
        "default_width": 1080,
        "default_height": 1920,
        "default_fps": 25,
        "transitions": sorted(TRANSITION_TYPES - {"none"}),
        "stock_bgm": stock,
    }


def list_projects(limit: int = 30) -> list[dict[str, Any]]:
    _ensure_tables()
    rows = fetchall("SELECT * FROM ve_projects ORDER BY id DESC LIMIT %s", (limit,)) or []
    out = []
    for r in rows:
        body = _parse_project(r)
        out.append(
            {
                "project_id": r.get("project_id"),
                "title": r.get("title"),
                "status": r.get("status"),
                "clip_count": len(body.get("video_track") or []),
                "created_at": str(r.get("created_at") or "") or None,
                "updated_at": str(r.get("updated_at") or "") or None,
            }
        )
    return out


def create_project(title: str = "未命名工程", *, width: int = 1080, height: int = 1920, fps: int = 25) -> dict[str, Any]:
    _ensure_tables()
    project_id = uuid.uuid4().hex[:16]
    body = _default_project_body((title or "未命名工程").strip() or "未命名工程")
    body["width"] = int(width or 1080)
    body["height"] = int(height or 1920)
    body["fps"] = int(fps or 25)
    body["project_id"] = project_id
    now = _now()
    execute(
        """
        INSERT INTO ve_projects (project_id, title, status, project_json, created_at, updated_at)
        VALUES (%s, %s, 'draft', %s, %s, %s)
        """,
        (project_id, body["title"], json.dumps(body, ensure_ascii=False), now, now),
    )
    write_json(projects_root() / f"{project_id}.json", body)
    return get_project(project_id)


def get_or_create_drama_project(drama_project_id: int, title: str, *, width: int = 1080, height: int = 1920) -> dict[str, Any]:
    """一个短剧项目只对应一个视频剪辑工程。"""
    _ensure_tables()
    rows = fetchall("SELECT * FROM ve_projects ORDER BY id DESC") or []
    for row in rows:
        body = _parse_project(row)
        if int(body.get("source_drama_project_id") or 0) == int(drama_project_id):
            return get_project(str(row["project_id"]))
    # 兼容升级前已经按短剧项目名称创建的工程：认领最新一个，避免再生成重复工程。
    for row in rows:
        if str(row.get("title") or "") != str(title):
            continue
        body = _parse_project(row)
        body["source_drama_project_id"] = int(drama_project_id)
        execute("UPDATE ve_projects SET project_json=%s,updated_at=%s WHERE project_id=%s", (json.dumps(body, ensure_ascii=False), _now(), row["project_id"]))
        write_json(projects_root() / f"{row['project_id']}.json", body)
        return get_project(str(row["project_id"]))
    project = create_project(title, width=width, height=height)
    body = {k: v for k, v in project.items() if k not in {"ok", "assets"}}
    body["source_drama_project_id"] = int(drama_project_id)
    execute("UPDATE ve_projects SET project_json=%s,updated_at=%s WHERE project_id=%s", (json.dumps(body, ensure_ascii=False), _now(), project["project_id"]))
    write_json(projects_root() / f"{project['project_id']}.json", body)
    return get_project(str(project["project_id"]))


def get_project(project_id: str) -> dict[str, Any]:
    _ensure_tables()
    row = fetchone("SELECT * FROM ve_projects WHERE project_id=%s", (project_id,))
    if not row:
        raise RuntimeError(f"工程不存在: {project_id}")
    body = _parse_project(row)
    assets = list_assets(project_id=project_id)
    return {"ok": True, **body, "assets": assets}


def list_assets(*, project_id: str = "", limit: int = 100) -> list[dict[str, Any]]:
    _ensure_tables()
    if project_id:
        rows = (
            fetchall(
                "SELECT * FROM ve_assets WHERE project_id=%s OR project_id='' ORDER BY id DESC LIMIT %s",
                (project_id, limit),
            )
            or []
        )
    else:
        rows = fetchall("SELECT * FROM ve_assets ORDER BY id DESC LIMIT %s", (limit,)) or []
    return [
        {
            "asset_id": r.get("asset_id"),
            "project_id": r.get("project_id"),
            "kind": r.get("kind"),
            "filename": r.get("filename"),
            "path": r.get("path"),
            "duration_sec": float(r.get("duration_sec") or 0),
            "size_bytes": int(r.get("size_bytes") or 0),
            "created_at": str(r.get("created_at") or "") or None,
            "stock": str(r.get("asset_id") or "").startswith("stock_"),
        }
        for r in rows
    ]


def delete_asset(asset_id: str, *, project_id: str = "") -> dict[str, Any]:
    """删除素材文件，并从指定工程时间线中移除引用。"""
    aid = str(asset_id).strip()
    if aid.startswith("stock_"):
        raise RuntimeError("内置配乐不可删除")
    row = _asset_row(asset_id)
    pid = (project_id or str(row.get("project_id") or "")).strip()

    if pid:
        detail = get_project(pid)
        video = [c for c in (detail.get("video_track") or []) if str(c.get("asset_id")) != aid]
        audio = [c for c in (detail.get("audio_track") or []) if str(c.get("asset_id")) != aid]
        set_timeline(
            pid,
            {
                "video_track": video,
                "audio_track": audio,
                "text_track": detail.get("text_track") or [],
                "width": detail.get("width"),
                "height": detail.get("height"),
                "fps": detail.get("fps"),
            },
        )

    execute("DELETE FROM ve_assets WHERE asset_id=%s", (aid,))
    path = Path(str(row.get("path") or ""))
    if path.is_file():
        parent = path.parent
        try:
            path.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
        # uploads/<asset_id>/...
        if parent.is_dir() and parent.name == aid:
            shutil.rmtree(parent, ignore_errors=True)
    thumbs = thumbs_root() / aid
    if thumbs.is_dir():
        shutil.rmtree(thumbs, ignore_errors=True)

    return {"ok": True, "asset_id": aid, "project_id": pid}


def delete_project(project_id: str) -> dict[str, Any]:
    """删除工程及其素材文件；成片任务记录保留。"""
    _ensure_tables()
    pid = str(project_id or "").strip()
    if not pid:
        raise RuntimeError("project_id 为空")
    row = fetchone("SELECT project_id FROM ve_projects WHERE project_id=%s", (pid,))
    if not row:
        raise RuntimeError(f"工程不存在: {pid}")

    assets = (
        fetchall("SELECT asset_id FROM ve_assets WHERE project_id=%s", (pid,)) or []
    )
    for item in assets:
        aid = str(item.get("asset_id") or "").strip()
        if not aid:
            continue
        try:
            # 工程即将删除，跳过时间线改写
            arow = _asset_row(aid)
            execute("DELETE FROM ve_assets WHERE asset_id=%s", (aid,))
            path = Path(str(arow.get("path") or ""))
            if path.is_file():
                parent = path.parent
                try:
                    path.unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass
                if parent.is_dir() and parent.name == aid:
                    shutil.rmtree(parent, ignore_errors=True)
            thumbs = thumbs_root() / aid
            if thumbs.is_dir():
                shutil.rmtree(thumbs, ignore_errors=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("video-edit: 删除工程素材失败 project=%s asset=%s err=%s", pid, aid, exc)

    execute("DELETE FROM ve_projects WHERE project_id=%s", (pid,))
    json_path = projects_root() / f"{pid}.json"
    if json_path.is_file():
        try:
            json_path.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    logger.info("video-edit: 已删除工程 %s（素材 %s 个）", pid, len(assets))
    return {"ok": True, "project_id": pid, "deleted_assets": len(assets)}


def _normalize_timeline(payload: dict[str, Any]) -> dict[str, Any]:
    video_track = []
    for i, clip in enumerate(payload.get("video_track") or []):
        if not isinstance(clip, dict):
            continue
        aid = str(clip.get("asset_id") or "").strip()
        if not aid:
            continue
        tin = float(clip.get("in") or 0)
        tout = float(clip.get("out") or 0)
        if tout <= tin:
            continue
        ttype, tdur = _normalize_transition(clip, index=len(video_track))
        item: dict[str, Any] = {"asset_id": aid, "in": tin, "out": tout}
        if ttype != "none" and tdur > 0:
            item["transition"] = ttype
            item["transition_dur"] = round(tdur, 3)
        # outro 先按非末段规范化写入；末段限制在二次遍历里收紧
        otype, odur = _normalize_outro(clip, is_last=False)
        if otype != "none" and odur > 0:
            item["outro"] = otype
            item["outro_dur"] = round(odur, 3)
        video_track.append(item)
    # 末段 outro 仅允许淡出类
    if video_track:
        last = video_track[-1]
        otype, odur = _normalize_outro(last, is_last=True)
        if otype != "none" and odur > 0:
            last["outro"] = otype
            last["outro_dur"] = round(odur, 3)
        else:
            last.pop("outro", None)
            last.pop("outro_dur", None)
    audio_track = []
    video_aids = {c["asset_id"] for c in video_track}
    for clip in payload.get("audio_track") or []:
        if not isinstance(clip, dict):
            continue
        aid = str(clip.get("asset_id") or "").strip()
        if not aid:
            continue
        # 同一视频素材进音轨会与画面原声叠混产生电音，直接丢弃
        if aid in video_aids:
            continue
        tin = float(clip.get("in") or 0)
        tout = float(clip.get("out") or 0)
        vol = float(clip.get("volume") if clip.get("volume") is not None else 0.3)
        vol = max(0.0, min(vol, 2.0))
        if tout <= tin:
            continue
        loop_raw = clip.get("loop")
        if loop_raw is None:
            loop = True
        else:
            loop = bool(loop_raw) if not isinstance(loop_raw, str) else loop_raw.strip().lower() in {
                "1", "true", "yes", "on",
            }
        audio_track.append(
            {"asset_id": aid, "in": tin, "out": tout, "volume": vol, "loop": loop}
        )
    text_track = []
    for item in payload.get("text_track") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        start = float(item.get("start") or 0)
        end = float(item.get("end") or 0)
        if end <= start:
            continue
        x = float(item.get("x") if item.get("x") is not None else 0.5)
        y = float(item.get("y") if item.get("y") is not None else 0.85)
        text_track.append(
            {
                "text": text[:200],
                "start": start,
                "end": end,
                "x": max(0.0, min(x, 1.0)),
                "y": max(0.0, min(y, 1.0)),
            }
        )
    return {
        "fps": int(payload.get("fps") or 25),
        "width": int(payload.get("width") or 1080),
        "height": int(payload.get("height") or 1920),
        "video_track": video_track,
        "audio_track": audio_track[:1],
        "text_track": text_track[:20],
    }


def update_project(
    project_id: str,
    *,
    title: str | None = None,
    timeline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _ensure_tables()
    row = fetchone("SELECT * FROM ve_projects WHERE project_id=%s", (project_id,))
    if not row:
        raise RuntimeError(f"工程不存在: {project_id}")
    body = _parse_project(row)
    if title is not None:
        body["title"] = (title or "").strip() or body["title"]
    if timeline is not None:
        norm = _normalize_timeline({**body, **timeline})
        body.update(norm)
    now = _now()
    execute(
        """
        UPDATE ve_projects SET title=%s, project_json=%s, updated_at=%s WHERE project_id=%s
        """,
        (body["title"], json.dumps(body, ensure_ascii=False), now, project_id),
    )
    write_json(projects_root() / f"{project_id}.json", body)
    return get_project(project_id)


def set_timeline(project_id: str, timeline: dict[str, Any]) -> dict[str, Any]:
    return update_project(project_id, timeline=timeline)


async def save_uploaded_asset(
    upload: Any,
    *,
    project_id: str = "",
    kind_hint: str = "",
) -> dict[str, Any]:
    _ensure_tables()
    filename = getattr(upload, "filename", None) or "upload.bin"
    safe = _safe_name(filename)
    suffix = Path(safe).suffix.lower()
    hint = (kind_hint or "").strip().lower()

    if hint == "audio":
        kind = "audio"
        if suffix and suffix not in AUDIO_EXTS:
            raise RuntimeError(f"不支持的音频格式: {suffix}")
    elif hint == "video":
        kind = "video"
        if suffix and suffix not in VIDEO_EXTS:
            raise RuntimeError(f"不支持的视频格式: {suffix}，支持 {', '.join(sorted(VIDEO_EXTS))}")
    elif hint in ("file", "doc", "other"):
        kind = "file"
    elif suffix in AUDIO_EXTS:
        kind = "audio"
    elif suffix in VIDEO_EXTS:
        kind = "video"
    else:
        kind = "file"

    ffdir = ""
    if kind in ("video", "audio"):
        ffdir = resolve_ffmpeg_dir("")
        if not ffdir:
            logger.error("video-edit: 上传素材失败，未找到 ffmpeg（project=%s）", project_id or "-")
            raise RuntimeError("未找到 ffmpeg，请先配置项目 vendor/ffmpeg")

    asset_id = uuid.uuid4().hex[:16]
    dest_dir = uploads_root() / asset_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe
    size = 0
    limit = max(1, int(os.environ.get("VIDEO_EDIT_MAX_UPLOAD_MB") or "8192")) * 1024 * 1024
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
    if size <= 0:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise RuntimeError("上传文件为空")

    duration = 0.0
    src_w = src_h = 0
    src_fps = 0.0
    suggest_w, suggest_h = 1080, 1920
    if kind in ("video", "audio") and ffdir:
        duration = probe_duration(dest, ffdir)
        if kind == "video":
            src_w, src_h, src_fps = probe_video_size(dest, ffdir)
            suggest_w, suggest_h = suggest_canvas_size(src_w, src_h)
    pid = (project_id or "").strip()
    execute(
        """
        INSERT INTO ve_assets (asset_id, project_id, kind, filename, path, duration_sec, size_bytes, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (asset_id, pid, kind, safe, str(dest.resolve()), duration, size, _now()),
    )
    return {
        "ok": True,
        "asset_id": asset_id,
        "project_id": pid,
        "kind": kind,
        "filename": safe,
        "path": str(dest.resolve()),
        "duration_sec": duration,
        "size_bytes": size,
        "width": src_w or None,
        "height": src_h or None,
        "fps": round(src_fps, 3) if src_fps > 0 else None,
        "suggest_width": suggest_w,
        "suggest_height": suggest_h,
    }


def register_file_asset(
    src: Path,
    *,
    project_id: str = "",
    filename: str = "",
    kind_hint: str = "video",
) -> dict[str, Any]:
    """将本地已有文件登记为剪辑素材（供自动化流水线复用，避免二次上传）。"""
    _ensure_tables()
    ffdir = resolve_ffmpeg_dir("")
    if not ffdir:
        raise RuntimeError("未找到 ffmpeg")
    path = Path(src)
    if not path.is_file():
        raise RuntimeError(f"文件不存在: {path}")
    safe = _safe_name(filename or path.name)
    suffix = Path(safe).suffix.lower()
    kind = "audio" if kind_hint == "audio" or suffix in AUDIO_EXTS else "video"
    if kind == "video" and suffix not in VIDEO_EXTS:
        raise RuntimeError(f"不支持的视频格式: {suffix}")
    if kind == "audio" and suffix not in AUDIO_EXTS:
        raise RuntimeError(f"不支持的音频格式: {suffix}")

    asset_id = uuid.uuid4().hex[:16]
    dest_dir = uploads_root() / asset_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe
    shutil.copy2(path, dest)
    size = dest.stat().st_size
    duration = probe_duration(dest, ffdir)
    pid = (project_id or "").strip()
    execute(
        """
        INSERT INTO ve_assets (asset_id, project_id, kind, filename, path, duration_sec, size_bytes, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (asset_id, pid, kind, safe, str(dest.resolve()), duration, size, _now()),
    )
    return {
        "ok": True,
        "asset_id": asset_id,
        "project_id": pid,
        "kind": kind,
        "filename": safe,
        "path": str(dest.resolve()),
        "duration_sec": duration,
        "size_bytes": size,
    }


def _asset_row(asset_id: str) -> dict[str, Any]:
    row = fetchone("SELECT * FROM ve_assets WHERE asset_id=%s", (asset_id,))
    if not row:
        raise RuntimeError(f"素材不存在: {asset_id}")
    path = Path(str(row.get("path") or ""))
    if not path.is_file():
        raise RuntimeError(f"素材文件缺失: {asset_id}")
    return row


def extract_frame_jpeg(asset_id: str, t: float = 0.0, *, width: int = 160) -> Path:
    """按时间点抽一帧 JPEG，带磁盘缓存，供时间线胶片 / 素材封面。"""
    row = _asset_row(asset_id)
    if str(row.get("kind") or "") != "video":
        raise RuntimeError("仅视频素材支持抽帧")
    src = Path(str(row["path"]))
    dur = float(row.get("duration_sec") or 0)
    tt = max(0.0, float(t or 0))
    if dur > 0.05:
        tt = min(tt, max(0.0, dur - 0.05))
    # 0.2s 粒度缓存，避免时间线缩放时打爆磁盘
    key = int(round(tt * 5))
    w = max(48, min(int(width or 160), 480))
    out_dir = thumbs_root() / asset_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"t{key}_w{w}.jpg"
    if out.is_file() and out.stat().st_size > 0:
        return out

    ffdir = resolve_ffmpeg_dir("")
    if not ffdir:
        logger.error("video-edit: 无法生成缩略图，未找到 ffmpeg（asset=%s）", asset_id)
        raise RuntimeError("未找到 ffmpeg")
    ffmpeg = _ffmpeg_bin(ffdir)
    seek = key / 5.0
    tmp = out.with_suffix(".tmp.jpg")
    cmd = [
        ffmpeg,
        "-y",
        "-ss",
        f"{seek:.3f}",
        "-i",
        str(src),
        "-frames:v",
        "1",
        "-vf",
        f"scale={w}:-2",
        "-q:v",
        "5",
        str(tmp),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size <= 0:
        tmp.unlink(missing_ok=True)
        err = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise RuntimeError(f"抽帧失败: {err or proc.returncode}")
    tmp.replace(out)
    return out


def _find_font() -> str | None:
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/Library/Fonts/Arial Unicode.ttf",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    ]
    for c in candidates:
        if Path(c).is_file():
            return c
    return None


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
        .replace("\n", " ")
    )


def _append_job_log(job_id: str, line: str) -> None:
    with _job_lock:
        info = _jobs.get(job_id)
        if info is not None:
            logs = info.setdefault("logs", [])
            logs.append(line)
            if len(logs) > 500:
                del logs[:-400]
    row = fetchone("SELECT logs_json FROM ve_jobs WHERE job_id=%s", (job_id,))
    logs: list[str] = []
    if row:
        try:
            logs = json.loads(row.get("logs_json") or "[]")
        except Exception:  # noqa: BLE001
            logs = []
    logs.append(line)
    execute(
        "UPDATE ve_jobs SET logs_json=%s WHERE job_id=%s",
        (json.dumps(logs[-400:], ensure_ascii=False), job_id),
    )


def _run_cmd(
    cmd: list[str],
    *,
    job_id: str,
    project_id: str | None = None,
    output_path: Path | str | None = None,
) -> subprocess.CompletedProcess[str]:
    _append_job_log(job_id, "运行: " + " ".join(shlex.quote(c) for c in cmd))
    with _job_lock:
        info = _jobs.get(job_id) or {}
        cancel_event = info.get("cancel_event")
        resolved_project_id = project_id or str(info.get("project_id") or "") or None
        deadline = info.get("deadline_monotonic")

    def set_process(proc: subprocess.Popen[str] | None) -> None:
        with _job_lock:
            if job_id in _jobs:
                _jobs[job_id]["proc"] = proc

    token = media_execution_context.set(
        {
            "service": "video-edit-runner",
            "runner_type": "video_edit",
            "job_id": job_id,
            "project_id": resolved_project_id,
            "cancel_check": cancel_event.is_set if isinstance(cancel_event, threading.Event) else None,
            "registry_dir": runner_registry_dir(),
            "deadline_monotonic": deadline,
        }
    )
    try:
        return run_media_process(
            cmd,
            timeout_sec=video_edit_execution_timeout_sec(),
            termination_grace_sec=runner_termination_grace_sec(),
            operation="video_edit",
            output_path=output_path,
            output_line_callback=lambda line: _append_job_log(job_id, line[-500:]),
            process_callback=set_process,
        )
    finally:
        media_execution_context.reset(token)


def _render_project(job_id: str, project_id: str) -> str:
    ffdir = resolve_ffmpeg_dir("")
    if not ffdir:
        logger.error("video-edit: 渲染中止，未找到 ffmpeg（project=%s job=%s）", project_id, job_id)
        raise RuntimeError("未找到 ffmpeg")
    ffmpeg = _ffmpeg_bin(ffdir)
    detail = get_project(project_id)
    video_track = detail.get("video_track") or []
    if not video_track:
        raise RuntimeError("视频轨为空，请先添加片段")
    fps = int(detail.get("fps") or 25)
    width = int(detail.get("width") or 1080)
    height = int(detail.get("height") or 1920)
    work = work_root() / job_id
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    segment_paths: list[Path] = []
    fade = 0.04  # 段首/段尾微淡入淡出，避免硬切爆音/电音感
    for i, clip in enumerate(video_track):
        row = _asset_row(str(clip["asset_id"]))
        if str(row.get("kind") or "") != "video":
            raise RuntimeError(f"片段 {clip['asset_id']} 不是视频素材")
        src = Path(str(row["path"]))
        tin = float(clip["in"])
        tout = float(clip["out"])
        if not (tout > tin):
            raise RuntimeError(f"片段 {i} 出点须大于入点")
        dur = tout - tin
        fade_d = min(fade, max(0.01, dur / 4.0))
        fade_out_st = max(0.0, dur - fade_d)
        seg = work / f"seg_{i:03d}.mp4"
        # 统一用 trim/atrim：高光前置等多段同文件剪切时，-ss/-t 易导致后段丢音
        vchain = (
            f"trim=start={tin:.3f}:end={tout:.3f},setpts=PTS-STARTPTS,"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},setsar=1"
        )
        achain = (
            f"atrim=start={tin:.3f}:end={tout:.3f},asetpts=PTS-STARTPTS,"
            f"aresample=44100:async=1:first_pts=0,"
            f"aformat=sample_rates=44100:channel_layouts=stereo,"
            f"afade=t=in:st=0:d={fade_d:.3f},"
            f"afade=t=out:st={fade_out_st:.3f}:d={fade_d:.3f}"
        )
        has_a = probe_has_audio(src, ffdir)
        if has_a:
            cmd = [
                ffmpeg, "-y",
                "-i", str(src),
                "-filter_complex", f"[0:v]{vchain}[v];[0:a]{achain}[a]",
                "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
                "-pix_fmt", "yuv420p",
                "-avoid_negative_ts", "make_zero",
                "-movflags", "+faststart",
                str(seg),
            ]
        else:
            cmd = [
                ffmpeg, "-y",
                "-i", str(src),
                "-f", "lavfi",
                "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                "-filter_complex",
                (
                    f"[0:v]{vchain}[v];"
                    f"[1:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
                    f"afade=t=in:st=0:d={fade_d:.3f},"
                    f"afade=t=out:st={fade_out_st:.3f}:d={fade_d:.3f}[a]"
                ),
                "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
                "-pix_fmt", "yuv420p",
                "-shortest",
                "-avoid_negative_ts", "make_zero",
                "-movflags", "+faststart",
                str(seg),
            ]
        _run_cmd(cmd, job_id=job_id)
        # 校验：有原声的素材导出后必须仍带音轨，否则后段拼接会「看起来有画面却无声」
        if has_a and not probe_has_audio(seg, ffdir):
            raise RuntimeError(
                f"片段 {i} 切出后丢失音轨（in={tin:.2f} out={tout:.2f}），请重试或换素材"
            )
        segment_paths.append(seg)

    merged = work / "merged.mp4"
    n = len(segment_paths)
    intros = [
        _normalize_transition(clip if isinstance(clip, dict) else {}, index=i)
        for i, clip in enumerate(video_track)
    ]
    junctions = [
        _effective_junction(
            video_track[i - 1] if isinstance(video_track[i - 1], dict) else {},
            video_track[i] if isinstance(video_track[i], dict) else {},
            cur_index=i,
        )
        for i in range(1, n)
    ]
    last_outro = (
        _normalize_outro(video_track[-1] if isinstance(video_track[-1], dict) else {}, is_last=True)
        if n
        else ("none", 0.0)
    )

    def _apply_last_fade_out(src: Path) -> Path:
        ot, od = last_outro
        if od < 0.05 or ot not in {"fadeblack", "fadewhite", "fade"}:
            return src
        color = "white" if ot == "fadewhite" else "black"
        total = max(0.1, probe_duration(src, ffdir))
        od = min(od, max(0.08, total * 0.45))
        st = max(0.0, total - od)
        faded = work / "merged_fadeout.mp4"
        _run_cmd(
            [
                ffmpeg, "-y", "-i", str(src),
                "-vf", f"fade=t=out:st={st:.3f}:d={od:.3f}:color={color}",
                "-af", f"afade=t=out:st={st:.3f}:d={od:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                str(faded),
            ],
            job_id=job_id,
        )
        _append_job_log(job_id, f"末段淡出: {ot} {od:.2f}s")
        return faded

    if n == 1:
        t0, d0 = intros[0]
        if d0 > 0.05 and t0 in {"fadeblack", "fadewhite", "fade"}:
            color = "white" if t0 == "fadewhite" else "black"
            faded = work / "merged_fadein.mp4"
            _run_cmd(
                [
                    ffmpeg, "-y", "-i", str(segment_paths[0]),
                    "-vf", f"fade=t=in:st=0:d={d0:.3f}:color={color}",
                    "-af", f"afade=t=in:st=0:d={d0:.3f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
                    "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart",
                    str(faded),
                ],
                job_id=job_id,
            )
            shutil.copy2(_apply_last_fade_out(faded), merged)
        else:
            shutil.copy2(_apply_last_fade_out(segment_paths[0]), merged)
    else:
        use_xfade = any(d > 0.05 and t != "none" for t, d in junctions)
        if not use_xfade:
            # 硬切：concat 滤镜
            concat_cmd: list[str] = [ffmpeg, "-y"]
            for p in segment_paths:
                concat_cmd += ["-i", str(p)]
            parts = "".join(f"[{i}:v][{i}:a]" for i in range(n))
            concat_cmd += [
                "-filter_complex",
                f"{parts}concat=n={n}:v=1:a=1[vout][aout]",
                "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                str(merged),
            ]
            _run_cmd(concat_cmd, job_id=job_id)
            faded = _apply_last_fade_out(merged)
            if faded != merged:
                shutil.copy2(faded, merged)
        else:
            seg_durs = [max(0.05, probe_duration(p, ffdir)) for p in segment_paths]
            xfade_cmd: list[str] = [ffmpeg, "-y"]
            for p in segment_paths:
                xfade_cmd += ["-i", str(p)]
            fc_parts: list[str] = []
            v_lab, a_lab = "0:v", "0:a"
            # 首段可选淡入
            t0, d0 = intros[0]
            if d0 > 0.05 and t0 in {"fadeblack", "fadewhite", "fade"}:
                color = "white" if t0 == "fadewhite" else "black"
                fc_parts.append(f"[0:v]fade=t=in:st=0:d={d0:.3f}:color={color}[v0]")
                fc_parts.append(f"[0:a]afade=t=in:st=0:d={d0:.3f}[a0]")
                v_lab, a_lab = "v0", "a0"
            timeline_len = seg_durs[0]
            for i in range(1, n):
                ttype, tdur = junctions[i - 1]
                if ttype == "none" or tdur < 0.05:
                    ttype, tdur = "fade", 0.12
                tdur = min(tdur, seg_durs[i - 1] * 0.45, seg_durs[i] * 0.45, 2.5)
                tdur = max(0.08, tdur)
                if ttype == "dissolve":
                    ttype = "fade"
                if ttype not in TRANSITION_TYPES or ttype == "none":
                    ttype = "fade"
                offset = max(0.0, timeline_len - tdur)
                v_out, a_out = f"v{i}", f"a{i}"
                fc_parts.append(
                    f"[{v_lab}][{i}:v]xfade=transition={ttype}:duration={tdur:.3f}:offset={offset:.3f}[{v_out}]"
                )
                fc_parts.append(
                    f"[{a_lab}][{i}:a]acrossfade=d={tdur:.3f}:c1=tri:c2=tri[{a_out}]"
                )
                v_lab, a_lab = v_out, a_out
                timeline_len = offset + seg_durs[i]
                _append_job_log(
                    job_id,
                    f"过渡 {i}: {ttype} {tdur:.2f}s (offset={offset:.2f})",
                )
            xfade_cmd += [
                "-filter_complex",
                ";".join(fc_parts),
                "-map", f"[{v_lab}]", "-map", f"[{a_lab}]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                str(merged),
            ]
            _run_cmd(xfade_cmd, job_id=job_id)
            faded = _apply_last_fade_out(merged)
            if faded != merged:
                shutil.copy2(faded, merged)

    if not probe_has_audio(merged, ffdir):
        # 全部片段本就无音则允许；否则视为拼接失败
        if any(
            probe_has_audio(Path(str(_asset_row(str(c["asset_id"]))["path"])), ffdir)
            for c in video_track
        ):
            raise RuntimeError("成片拼接后音轨丢失，请重试渲染")

    current = merged
    video_aids = {str(c.get("asset_id") or "") for c in video_track}
    # 过滤误放的「原声」：同一视频素材再进 audio_track 会与画面原声叠混 → 相位电音
    raw_audio_track = list(detail.get("audio_track") or [])
    audio_track = []
    for aclip in raw_audio_track:
        aid = str(aclip.get("asset_id") or "")
        if not aid:
            continue
        if aid in video_aids:
            _append_job_log(
                job_id,
                f"已跳过重复原声音轨 asset={aid}（与 video_track 相同，避免叠混电音）",
            )
            continue
        try:
            _asset_row(aid)
        except Exception:  # noqa: BLE001
            continue
        # 仅混独立音频或明确非画面轨素材
        audio_track.append(aclip)

    if audio_track:
        aclip = audio_track[0]
        arow = _asset_row(str(aclip["asset_id"]))
        asrc = Path(str(arow["path"]))
        tin = float(aclip["in"])
        tout = float(aclip["out"])
        vol = float(aclip.get("volume") if aclip.get("volume") is not None else 0.3)
        # 原声已在画面轨，BGM 音量过高容易糊；默认压到更安全区间
        vol = max(0.0, min(vol, 0.5))
        loop = True if aclip.get("loop") is None else bool(aclip.get("loop"))
        mixed = work / "with_bgm.mp4"
        video_dur = max(0.1, probe_duration(current, ffdir))
        bgm_span = max(0.1, tout - tin)
        # 循环铺满成片：先 atrim 选段，再 aloop，再裁到成片时长
        if loop and bgm_span + 0.05 < video_dur:
            loops_needed = int(video_dur / bgm_span) + 2
            loop_samples = max(1024, int(bgm_span * 44100))
            bgm_chain = (
                f"atrim=start={tin:.3f}:end={tout:.3f},asetpts=PTS-STARTPTS,"
                f"aloop=loop={loops_needed}:size={loop_samples},"
                f"atrim=0:{video_dur:.3f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d=0.08,"
                f"afade=t=out:st={max(0.0, video_dur - 0.35):.3f}:d=0.35,"
                f"volume={vol:.3f},aformat=sample_rates=44100:channel_layouts=stereo"
            )
            _append_job_log(job_id, f"BGM 循环铺满成片 ({bgm_span:.1f}s → {video_dur:.1f}s)")
        else:
            use_end = tin + min(bgm_span, video_dur + 0.05)
            bgm_chain = (
                f"atrim=start={tin:.3f}:end={use_end:.3f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d=0.05,"
                f"volume={vol:.3f},aformat=sample_rates=44100:channel_layouts=stereo"
            )
        if probe_has_audio(current, ffdir):
            filter_complex = (
                f"[0:a]aformat=sample_rates=44100:channel_layouts=stereo[a0];"
                f"[1:a]{bgm_chain}[a1];"
                f"[a0][a1]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
            )
        else:
            filter_complex = f"[1:a]{bgm_chain}[aout]"
        mix_cmd = [
            ffmpeg, "-y", "-i", str(current), "-i", str(asrc),
            "-filter_complex", filter_complex,
            "-map", "0:v", "-map", "[aout]",
            "-c:v", "copy", "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
            "-shortest",
            "-movflags", "+faststart", str(mixed),
        ]
        _run_cmd(mix_cmd, job_id=job_id)
        current = mixed
    # 无 BGM 时直接保留片段原声，不再替换为静音

    texts = detail.get("text_track") or []
    if texts:
        burned = work / "with_text.mp4"
        font = _find_font()
        filters = []
        for t in texts:
            esc = _escape_drawtext(str(t["text"]))
            start = float(t["start"])
            end = float(t["end"])
            x = float(t.get("x") or 0.5)
            y = float(t.get("y") or 0.85)
            font_opt = f":fontfile='{font}'" if font else ""
            filters.append(
                f"drawtext=text='{esc}'{font_opt}:fontsize=48:fontcolor=white:borderw=3:bordercolor=black:"
                f"x=(w*{x:.3f})-text_w/2:y=(h*{y:.3f})-text_h/2:"
                f"enable='between(t,{start:.3f},{end:.3f})'"
            )
        vf = ",".join(filters)
        try:
            _run_cmd(
                [
                    ffmpeg, "-y", "-i", str(current), "-vf", vf,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-c:a", "copy", "-movflags", "+faststart", str(burned),
                ],
                job_id=job_id,
            )
            current = burned
        except Exception as exc:  # noqa: BLE001
            _append_job_log(job_id, f"字幕烧录失败，已跳过字幕继续导出: {exc}")

    day = datetime.now().strftime("%Y-%m-%d")
    out_dir = exports_root() / day
    out_dir.mkdir(parents=True, exist_ok=True)
    export_path = out_dir / f"{project_id}_{job_id}.mp4"
    # concat -c copy 后 moov 常在文件尾，浏览器流式预览会把时长读成第一段；
    # 最终再 remux +faststart，保证成片预览显示完整时长。
    finalized = work / "export_faststart.mp4"
    _run_cmd(
        [
            ffmpeg,
            "-y",
            "-i",
            str(current),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(finalized),
        ],
        job_id=job_id,
    )
    shutil.copy2(finalized, export_path)
    return str(export_path.resolve())


def _run_job_thread(job_id: str, project_id: str) -> None:
    try:
        export_path = _render_project(job_id, project_id)
        execute(
            "UPDATE ve_jobs SET status='success', export_path=%s, finished_at=%s WHERE job_id=%s",
            (export_path, _now(), job_id),
        )
        execute(
            "UPDATE ve_projects SET status='exported', updated_at=%s WHERE project_id=%s",
            (_now(), project_id),
        )
        _append_job_log(job_id, f"导出完成: {export_path}")
    except MediaExecutionCancelled as exc:
        logger.info("video edit render cancelled job=%s project=%s", job_id, project_id)
        execute(
            "UPDATE ve_jobs SET status='cancelled', error_summary=%s, finished_at=%s WHERE job_id=%s",
            (str(exc)[:500], _now(), job_id),
        )
        _append_job_log(job_id, f"已取消: {exc}")
    except Exception as exc:  # noqa: BLE001
        logger.exception("video edit render failed")
        execute(
            "UPDATE ve_jobs SET status='failed', error_summary=%s, finished_at=%s WHERE job_id=%s",
            (str(exc)[:500], _now(), job_id),
        )
        _append_job_log(job_id, f"失败: {exc}")
    finally:
        shutil.rmtree(work_root() / job_id, ignore_errors=True)
        with _job_lock:
            _jobs.pop(job_id, None)


def start_render(project_id: str) -> dict[str, Any]:
    _ensure_tables()
    get_project(project_id)
    ffdir = resolve_ffmpeg_dir("")
    if not ffdir:
        logger.error("video-edit: 无法开始渲染，未找到 ffmpeg（project=%s）", project_id)
        raise RuntimeError("未找到 ffmpeg")
    with _job_lock:
        running = _running_ids_unlocked()
        limit = max_concurrent_jobs()
        if len(running) >= limit:
            raise RuntimeError(f"渲染并发已满（{len(running)}/{limit}），请稍后再试")
        job_id = uuid.uuid4().hex[:16]
        _jobs[job_id] = {
            "proc": None,
            "thread": None,
            "logs": [],
            "cancel_event": threading.Event(),
            "project_id": project_id,
            "deadline_monotonic": time.monotonic() + video_edit_execution_timeout_sec(),
        }

    execute(
        """
        INSERT INTO ve_jobs (job_id, project_id, status, export_path, logs_json, created_at)
        VALUES (%s, %s, 'running', '', %s, %s)
        """,
        (job_id, project_id, "[]", _now()),
    )
    thread = threading.Thread(target=_run_job_thread, args=(job_id, project_id), daemon=True)
    with _job_lock:
        if job_id in _jobs:
            _jobs[job_id]["thread"] = thread
    thread.start()
    return {
        "ok": True,
        "job_id": job_id,
        "project_id": project_id,
        "status": "running",
        "message": "已开始渲染",
        "running_count": len(running) + 1,
        "max_concurrent": limit,
    }


def stop_job(job_id: str | None = None) -> dict[str, Any]:
    with _job_lock:
        if job_id:
            targets = [job_id] if job_id in _jobs else []
        else:
            targets = list(_running_ids_unlocked())
        stopped = []
        for jid in targets:
            event = (_jobs.get(jid) or {}).get("cancel_event")
            if isinstance(event, threading.Event):
                event.set()
                stopped.append(jid)
    for jid in stopped:
        _append_job_log(jid, "已请求停止渲染")
    return {"ok": True, "stopped": stopped}


def shutdown_runners(*, reason: str) -> None:
    with _job_lock:
        targets = [(jid, dict(info)) for jid, info in _jobs.items()]
        for _jid, info in targets:
            event = info.get("cancel_event")
            if isinstance(event, threading.Event):
                event.set()
    for jid, info in targets:
        proc = info.get("proc")
        logger.info(
            "service=video-edit-runner event=shutdown_requested runner_type=video_edit "
            "job_id=%s project_id=%s pid=%s pgid=%s shutdown_reason=%s",
            jid, info.get("project_id", "-"), getattr(proc, "pid", "-"),
            getattr(proc, "pid", "-") if os.name == "posix" else "-", reason,
        )
        thread = info.get("thread")
        if isinstance(thread, threading.Thread) and thread is not threading.current_thread():
            thread.join(timeout=runner_termination_grace_sec() + 5)


def recover_orphan_runners() -> list[int]:
    return cleanup_orphan_media_processes(
        runner_registry_dir(), termination_grace_sec=runner_termination_grace_sec()
    )


def list_jobs(limit: int = 30) -> list[dict[str, Any]]:
    _ensure_tables()
    rows = fetchall("SELECT * FROM ve_jobs ORDER BY id DESC LIMIT %s", (limit,)) or []
    running = set(list_running_job_ids())
    titles: dict[str, str] = {}
    for r in rows:
        pid = str(r.get("project_id") or "")
        if pid and pid not in titles:
            prow = fetchone("SELECT title FROM ve_projects WHERE project_id=%s", (pid,))
            titles[pid] = str((prow or {}).get("title") or "") or pid[:8]
    return [
        {
            "job_id": str(r.get("job_id") or ""),
            "project_id": r.get("project_id"),
            "project_title": titles.get(str(r.get("project_id") or ""), ""),
            "status": r.get("status"),
            "export_path": r.get("export_path") or "",
            "error_summary": r.get("error_summary"),
            "created_at": str(r.get("created_at") or "") or None,
            "finished_at": str(r.get("finished_at") or "") or None,
            "active": str(r.get("job_id") or "") in running,
        }
        for r in rows
    ]


def get_job(job_id: str) -> dict[str, Any]:
    _ensure_tables()
    row = fetchone("SELECT * FROM ve_jobs WHERE job_id=%s", (job_id,))
    if not row:
        raise RuntimeError(f"任务不存在: {job_id}")
    logs: list[str] = []
    try:
        logs = json.loads(row.get("logs_json") or "[]")
    except Exception:  # noqa: BLE001
        logs = []
    with _job_lock:
        info = _jobs.get(job_id)
        if info and info.get("logs"):
            logs = list(info["logs"])[-400:]
        active = bool(info is not None and (info.get("proc") is None or _proc_alive(info.get("proc"))))
    export_path = str(row.get("export_path") or "")
    export_name = Path(export_path).name if export_path else ""
    duration_sec: float | None = None
    width = height = 0
    if export_path and Path(export_path).is_file():
        try:
            ffdir = resolve_ffmpeg_dir("")
            if ffdir:
                duration_sec = round(probe_duration(Path(export_path), ffdir), 2)
                width, height, _fps = probe_video_size(Path(export_path), ffdir)
        except Exception:  # noqa: BLE001
            duration_sec = None
    return {
        "ok": True,
        "job_id": row.get("job_id"),
        "project_id": row.get("project_id"),
        "status": row.get("status"),
        "export_path": export_path,
        "export_name": export_name,
        "duration_sec": duration_sec,
        "width": width or None,
        "height": height or None,
        "error_summary": row.get("error_summary"),
        "created_at": str(row.get("created_at") or "") or None,
        "finished_at": str(row.get("finished_at") or "") or None,
        "logs": logs,
        "active": active,
    }


def reap_stale_running_jobs() -> int:
    recover_orphan_runners()
    _ensure_tables()
    rows = fetchall("SELECT job_id FROM ve_jobs WHERE status='running'") or []
    running = set(list_running_job_ids())
    n = 0
    for r in rows:
        jid = str(r.get("job_id") or "")
        if jid in running:
            continue
        execute(
            """
            UPDATE ve_jobs SET status='failed', error_summary=%s, finished_at=%s
            WHERE job_id=%s AND status='running'
            """,
            ("渲染中断（服务重启或进程退出）", _now(), jid),
        )
        n += 1
    return n


def export_download_path(job_id: str) -> Path:
    detail = get_job(job_id)
    path = Path(str(detail.get("export_path") or ""))
    if not path.is_file():
        raise RuntimeError("成片尚未生成或不存在")
    try:
        path.resolve().relative_to(exports_root().resolve())
    except ValueError as exc:
        raise RuntimeError("非法导出路径") from exc
    return path
