"""视频审核（短剧成片质检）服务。"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.db import ensure_schema, execute, fetchall, fetchone
from backend.services.module_settings import (
    SECRET_PLACEHOLDER,
    env_first,
    module_data_dir,
    pick_secret,
    public_secret_fields,
    resolve_cred,
    write_json,
    write_text,
)

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.exchangetoken.ai/v1"
DEFAULT_MODEL = "gemini-3.5-flash"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".flv", ".wmv", ".ts", ".webm"}

# EvaDance 项目根：backend/plugins/tools_video_review/service.py → ../../..
PROJECT_ROOT = Path(__file__).resolve().parents[3]
ENGINE_SCRIPT = PROJECT_ROOT / "backend" / "integrations" / "video_review" / "check_dramas.py"
VENDOR_FFMPEG_ROOT = PROJECT_ROOT / "vendor" / "ffmpeg"

REPORT_RE = re.compile(r"报告已生成[:：]?\s*\n?\s*(.+\.xlsx)")
INLINE_REPORT_RE = re.compile(r"(/.+?\.xlsx)")

_job_lock = threading.Lock()
_runtime: dict[str, Any] = {
    "proc": None,
    "job_id": None,
    "log_q": queue.Queue(),
    "logs": [],
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _as_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _host_arch() -> str:
    return os.uname().machine if hasattr(os, "uname") else "arm64"


def ensure_project_dirs() -> None:
    """确保项目内产物 / vendor 目录存在。"""
    module_data_dir("tools", "video-review", "jobs")
    (VENDOR_FFMPEG_ROOT / _host_arch()).mkdir(parents=True, exist_ok=True)
    (VENDOR_FFMPEG_ROOT / "arm64").mkdir(parents=True, exist_ok=True)
    (VENDOR_FFMPEG_ROOT / "x86_64").mkdir(parents=True, exist_ok=True)


def ensure_project_ffmpeg() -> str:
    """
    解析并尽量补齐项目内 ffmpeg/ffprobe。
    优先：vendor/ffmpeg/<arch> → 配置路径 → PATH → imageio-ffmpeg（仅 ffmpeg）。
    """
    ensure_project_dirs()
    arch = _host_arch()
    vendor_dir = VENDOR_FFMPEG_ROOT / arch
    ffmpeg_bin = vendor_dir / "ffmpeg"
    ffprobe_bin = vendor_dir / "ffprobe"

    if ffmpeg_bin.is_file() and os.access(ffmpeg_bin, os.X_OK):
        return str(vendor_dir)

    # imageio-ffmpeg 可提供 ffmpeg；ffprobe 仍依赖 vendor 完整包
    try:
        import imageio_ffmpeg

        src = imageio_ffmpeg.get_ffmpeg_exe()
        if src and Path(src).is_file() and not ffmpeg_bin.exists():
            shutil.copy2(src, ffmpeg_bin)
            ffmpeg_bin.chmod(0o755)
            logger.info("已将 imageio-ffmpeg 拷入项目 vendor: %s", ffmpeg_bin)
    except Exception:  # noqa: BLE001
        logger.debug("imageio-ffmpeg bootstrap failed", exc_info=True)

    if ffmpeg_bin.is_file() and os.access(ffmpeg_bin, os.X_OK):
        # ffprobe 缺失时尝试用同目录系统 ffprobe，或接受仅有 ffmpeg（时长读取可能失败）
        if not ffprobe_bin.is_file():
            which_p = shutil.which("ffprobe")
            if which_p:
                try:
                    shutil.copy2(which_p, ffprobe_bin)
                    ffprobe_bin.chmod(0o755)
                except Exception:  # noqa: BLE001
                    pass
        return str(vendor_dir)

    which = shutil.which("ffmpeg")
    if which:
        parent = Path(which).parent
        # 同步进项目 vendor，后续都走项目路径
        try:
            shutil.copy2(which, ffmpeg_bin)
            ffmpeg_bin.chmod(0o755)
            wp = shutil.which("ffprobe")
            if wp:
                shutil.copy2(wp, ffprobe_bin)
                ffprobe_bin.chmod(0o755)
            return str(vendor_dir)
        except Exception:  # noqa: BLE001
            return str(parent)
    return ""


def _ensure_extra_columns() -> None:
    """幂等补齐 vr_settings / vr_jobs 扩展列。"""
    alters = [
        ("vr_settings", "default_blooper", "TINYINT NOT NULL DEFAULT 1"),
        ("vr_settings", "default_cncheck", "TINYINT NOT NULL DEFAULT 1"),
        ("vr_settings", "default_stylecheck", "TINYINT NOT NULL DEFAULT 1"),
        ("vr_settings", "default_contcheck", "TINYINT NOT NULL DEFAULT 1"),
        ("vr_settings", "default_violcheck", "TINYINT NOT NULL DEFAULT 1"),
        ("vr_settings", "default_viol_region", "VARCHAR(32) NOT NULL DEFAULT 'general'"),
        ("vr_jobs", "inputs_json", "MEDIUMTEXT NULL"),
        ("vr_jobs", "options_json", "TEXT NULL"),
    ]
    for table, col, decl in alters:
        row = fetchone(
            """
            SELECT COUNT(*) AS c FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s
            """,
            (table, col),
        ) or {}
        if int(row.get("c") or 0) == 0:
            try:
                execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            except Exception:  # noqa: BLE001
                logger.debug("alter %s.%s failed", table, col, exc_info=True)


def _ensure_tables() -> None:
    ensure_schema()
    ensure_project_dirs()
    execute(
        """
        CREATE TABLE IF NOT EXISTS vr_settings (
          id TINYINT NOT NULL PRIMARY KEY,
          api_base_url VARCHAR(512) NOT NULL DEFAULT 'https://api.exchangetoken.ai/v1',
          api_key VARCHAR(1024) NOT NULL DEFAULT '',
          model_name VARCHAR(128) NOT NULL DEFAULT 'gemini-3.5-flash',
          ffmpeg_dir VARCHAR(1024) NOT NULL DEFAULT '',
          default_lang VARCHAR(32) NOT NULL DEFAULT '',
          default_mode VARCHAR(32) NOT NULL DEFAULT 'balanced',
          default_blooper TINYINT NOT NULL DEFAULT 1,
          default_cncheck TINYINT NOT NULL DEFAULT 1,
          default_stylecheck TINYINT NOT NULL DEFAULT 1,
          default_contcheck TINYINT NOT NULL DEFAULT 1,
          default_violcheck TINYINT NOT NULL DEFAULT 1,
          default_viol_region VARCHAR(32) NOT NULL DEFAULT 'general',
          updated_at DATETIME NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    execute(
        """
        CREATE TABLE IF NOT EXISTS vr_jobs (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
          job_id VARCHAR(64) NOT NULL,
          status VARCHAR(32) NOT NULL DEFAULT 'pending',
          mode VARCHAR(32) NOT NULL DEFAULT 'balanced',
          lang VARCHAR(32) NOT NULL DEFAULT '',
          input_summary TEXT NULL,
          inputs_json MEDIUMTEXT NULL,
          options_json TEXT NULL,
          video_count INT NOT NULL DEFAULT 0,
          artifact_dir VARCHAR(1024) NOT NULL DEFAULT '',
          report_paths_json TEXT NULL,
          error_summary TEXT NULL,
          created_at DATETIME NULL,
          finished_at DATETIME NULL,
          UNIQUE KEY uk_vr_jobs_job_id (job_id),
          KEY idx_vr_jobs_created (created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    _ensure_extra_columns()
    if not fetchone("SELECT id FROM vr_settings WHERE id = 1"):
        default_ff = str(VENDOR_FFMPEG_ROOT / _host_arch())
        execute(
            """
            INSERT INTO vr_settings
              (id, api_base_url, api_key, model_name, ffmpeg_dir, default_lang, default_mode,
               default_blooper, default_cncheck, default_stylecheck, default_contcheck,
               default_violcheck, default_viol_region, updated_at)
            VALUES (1, %s, %s, %s, %s, %s, %s, 1, 1, 1, 1, 1, 'general', %s)
            """,
            (
                env_first("VIDEO_REVIEW_BASE_URL") or DEFAULT_BASE_URL,
                env_first("VIDEO_REVIEW_API_KEY") or "",
                env_first("VIDEO_REVIEW_MODEL") or DEFAULT_MODEL,
                env_first("VIDEO_REVIEW_FFMPEG_DIR") or default_ff,
                "",
                "balanced",
                _now(),
            ),
        )
    # 空 ffmpeg_dir 时写入项目 vendor 路径
    row = fetchone("SELECT ffmpeg_dir FROM vr_settings WHERE id=1") or {}
    if not str(row.get("ffmpeg_dir") or "").strip():
        execute(
            "UPDATE vr_settings SET ffmpeg_dir=%s, updated_at=%s WHERE id=1",
            (str(VENDOR_FFMPEG_ROOT / _host_arch()), _now()),
        )
    ensure_project_ffmpeg()


def ensure_vr_settings() -> dict[str, Any]:
    _ensure_tables()
    return fetchone("SELECT * FROM vr_settings WHERE id = 1") or {}


def get_vr_settings_public() -> dict[str, Any]:
    row = ensure_vr_settings()
    key = public_secret_fields(row.get("api_key"))
    ffdir = resolve_ffmpeg_dir(row.get("ffmpeg_dir") or "")
    return {
        "ok": True,
        "api_base_url": row.get("api_base_url") or DEFAULT_BASE_URL,
        "api_key_masked": key["masked"] or SECRET_PLACEHOLDER,
        "has_api_key": bool(key["has_secret"]),
        "model_name": row.get("model_name") or DEFAULT_MODEL,
        "ffmpeg_dir": row.get("ffmpeg_dir") or str(VENDOR_FFMPEG_ROOT / _host_arch()),
        "ffmpeg_resolved": ffdir,
        "default_lang": row.get("default_lang") or "",
        "default_mode": row.get("default_mode") or "balanced",
        "default_blooper": _as_bool(row.get("default_blooper"), True),
        "default_cncheck": _as_bool(row.get("default_cncheck"), True),
        "default_stylecheck": _as_bool(row.get("default_stylecheck"), True),
        "default_contcheck": _as_bool(row.get("default_contcheck"), True),
        "default_violcheck": _as_bool(row.get("default_violcheck"), True),
        "default_viol_region": row.get("default_viol_region") or "general",
        "ffmpeg_available": bool(ffdir),
        "engine_ready": ENGINE_SCRIPT.is_file(),
        "project_root": str(PROJECT_ROOT),
        "artifact_root": str(module_data_dir("tools", "video-review")),
        "updated_at": str(row.get("updated_at") or "") or None,
    }


def update_vr_settings(
    *,
    api_base_url: str | None = None,
    api_key: str | None = None,
    model_name: str | None = None,
    ffmpeg_dir: str | None = None,
    default_lang: str | None = None,
    default_mode: str | None = None,
    default_blooper: bool | None = None,
    default_cncheck: bool | None = None,
    default_stylecheck: bool | None = None,
    default_contcheck: bool | None = None,
    default_violcheck: bool | None = None,
    default_viol_region: str | None = None,
) -> dict[str, Any]:
    row = ensure_vr_settings()
    base = api_base_url if api_base_url is not None else (row.get("api_base_url") or DEFAULT_BASE_URL)
    model = model_name if model_name is not None else (row.get("model_name") or DEFAULT_MODEL)
    ffdir = ffmpeg_dir if ffmpeg_dir is not None else (row.get("ffmpeg_dir") or "")
    lang = default_lang if default_lang is not None else (row.get("default_lang") or "")
    mode = default_mode if default_mode is not None else (row.get("default_mode") or "balanced")
    if mode not in {"fast", "balanced", "low"}:
        mode = "balanced"
    region = (
        default_viol_region
        if default_viol_region is not None
        else (row.get("default_viol_region") or "general")
    )
    if region not in {"general", "low", "high", "metap"}:
        region = "general"
    key = pick_secret(api_key, row.get("api_key"), "VIDEO_REVIEW_API_KEY")
    # 相对路径相对项目根解析后存绝对路径
    ff_text = str(ffdir).strip()
    if ff_text and not Path(ff_text).is_absolute():
        ff_text = str((PROJECT_ROOT / ff_text).resolve())
    execute(
        """
        UPDATE vr_settings
        SET api_base_url=%s, api_key=%s, model_name=%s, ffmpeg_dir=%s,
            default_lang=%s, default_mode=%s,
            default_blooper=%s, default_cncheck=%s, default_stylecheck=%s,
            default_contcheck=%s, default_violcheck=%s, default_viol_region=%s,
            updated_at=%s
        WHERE id=1
        """,
        (
            str(base).strip(),
            key or "",
            str(model).strip(),
            ff_text,
            str(lang).strip(),
            mode,
            1 if _as_bool(default_blooper, _as_bool(row.get("default_blooper"), True)) else 0,
            1 if _as_bool(default_cncheck, _as_bool(row.get("default_cncheck"), True)) else 0,
            1 if _as_bool(default_stylecheck, _as_bool(row.get("default_stylecheck"), True)) else 0,
            1 if _as_bool(default_contcheck, _as_bool(row.get("default_contcheck"), True)) else 0,
            1 if _as_bool(default_violcheck, _as_bool(row.get("default_violcheck"), True)) else 0,
            region,
            _now(),
        ),
    )
    ensure_project_ffmpeg()
    return get_vr_settings_public()


def resolve_ffmpeg_dir(configured: str = "") -> str:
    ensure_project_dirs()
    cands: list[Path] = []
    text = (configured or "").strip()
    if text:
        p = Path(text)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        cands.append(p)
    arch = _host_arch()
    cands.extend(
        [
            VENDOR_FFMPEG_ROOT / arch,
            VENDOR_FFMPEG_ROOT / "arm64",
            VENDOR_FFMPEG_ROOT / "x86_64",
        ]
    )
    for d in cands:
        if (d / "ffmpeg").is_file() and os.access(d / "ffmpeg", os.X_OK):
            return str(d.resolve())
    return ensure_project_ffmpeg()


def collect_video_count(inputs: list[str]) -> int:
    n = 0
    for inp in inputs:
        p = Path(inp)
        if p.is_dir():
            for f in p.rglob("*"):
                if f.is_file() and f.suffix.lower() in VIDEO_EXTS:
                    n += 1
        elif p.is_file() and p.suffix.lower() in VIDEO_EXTS:
            n += 1
    return n


def scan_inputs(raw_inputs: list[str]) -> dict[str, Any]:
    cleaned: list[str] = []
    bad: list[str] = []
    for item in raw_inputs:
        p = str(item or "").strip().strip("'\"")
        if not p:
            continue
        if Path(p).exists():
            cleaned.append(p)
        else:
            bad.append(p)
    return {
        "ok": True,
        "count": collect_video_count(cleaned),
        "valid": cleaned,
        "invalid": bad,
    }


def pick_folders_macos() -> dict[str, Any]:
    script = (
        'set chosen to choose folder with prompt "选择视频文件夹（可 Shift/Cmd 多选）" '
        "with multiple selections allowed\n"
        "set LF to ASCII character 10\n"
        'set pathList to ""\n'
        "repeat with f in chosen\n"
        "    set pathList to pathList & POSIX path of f & LF\n"
        "end repeat\n"
        "return pathList"
    )
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": True, "cancelled": True, "paths": []}
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"无法调用系统文件夹选择: {exc}") from exc
    if result.returncode != 0:
        return {"ok": True, "cancelled": True, "paths": []}
    paths = [p.strip().rstrip("/") + "/" for p in result.stdout.splitlines() if p.strip()]
    return {"ok": True, "cancelled": False, "paths": paths}


def list_jobs(limit: int = 30) -> list[dict[str, Any]]:
    _ensure_tables()
    rows = fetchall("SELECT * FROM vr_jobs ORDER BY id DESC LIMIT %s", (limit,)) or []
    out = []
    for r in rows:
        reports = []
        try:
            reports = json.loads(r.get("report_paths_json") or "[]")
        except Exception:  # noqa: BLE001
            reports = []
        out.append(
            {
                "job_id": r.get("job_id"),
                "status": r.get("status"),
                "mode": r.get("mode"),
                "lang": r.get("lang"),
                "input_summary": r.get("input_summary"),
                "video_count": r.get("video_count"),
                "artifact_dir": r.get("artifact_dir"),
                "report_paths": reports,
                "error_summary": r.get("error_summary"),
                "created_at": str(r.get("created_at") or "") or None,
                "finished_at": str(r.get("finished_at") or "") or None,
            }
        )
    return out


def get_job(job_id: str) -> dict[str, Any]:
    _ensure_tables()
    row = fetchone("SELECT * FROM vr_jobs WHERE job_id=%s", (job_id,))
    if not row:
        raise RuntimeError(f"任务不存在: {job_id}")
    reports: list[str] = []
    try:
        reports = json.loads(row.get("report_paths_json") or "[]")
    except Exception:  # noqa: BLE001
        reports = []
    logs: list[str] = []
    art = Path(str(row.get("artifact_dir") or ""))
    log_file = art / "run.log"
    if log_file.is_file():
        try:
            logs = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]
        except Exception:  # noqa: BLE001
            logs = []
    with _job_lock:
        if _runtime.get("job_id") == job_id:
            logs = list(_runtime.get("logs") or logs)
    return {
        "ok": True,
        "job_id": row.get("job_id"),
        "status": row.get("status"),
        "mode": row.get("mode"),
        "lang": row.get("lang"),
        "input_summary": row.get("input_summary"),
        "video_count": row.get("video_count"),
        "artifact_dir": row.get("artifact_dir"),
        "report_paths": reports,
        "error_summary": row.get("error_summary"),
        "created_at": str(row.get("created_at") or "") or None,
        "finished_at": str(row.get("finished_at") or "") or None,
        "logs": logs,
        "active": _runtime.get("job_id") == job_id and _runtime.get("proc") is not None,
    }


def reap_stale_running_jobs() -> int:
    _ensure_tables()
    rows = fetchall("SELECT job_id FROM vr_jobs WHERE status='running'") or []
    n = 0
    for r in rows:
        jid = str(r.get("job_id") or "")
        with _job_lock:
            if _runtime.get("job_id") == jid and _runtime.get("proc") is not None:
                continue
        execute(
            """
            UPDATE vr_jobs SET status='failed', error_summary=%s, finished_at=%s
            WHERE job_id=%s AND status='running'
            """,
            ("审核中断（服务重启或进程退出）", _now(), jid),
        )
        n += 1
    return n


def _build_cmd(payload: dict[str, Any], *, output: str) -> list[str]:
    cmd = [sys.executable or "python3", str(ENGINE_SCRIPT)]
    mode = payload.get("mode") or "balanced"
    if mode == "fast":
        cmd += ["--workers", str(payload.get("workers", 12)), "--frame-workers", str(payload.get("frame_workers", 8))]
    elif mode == "low":
        cmd += [
            "--low-spec",
            "--batch-size",
            str(payload.get("batch_size", 20)),
            "--batch-pause",
            str(payload.get("batch_pause", 3)),
        ]
    else:
        cmd += [
            "--balanced",
            "--batch-size",
            str(payload.get("batch_size", 8)),
            "--batch-pause",
            str(payload.get("batch_pause", 3)),
        ]
    lang = (payload.get("lang") or "").strip()
    if lang:
        cmd += ["--lang", lang]
    if payload.get("blooper") is False:
        cmd += ["--no-blooper"]
    if payload.get("cncheck") is False:
        cmd += ["--no-cncheck"]
    if payload.get("stylecheck") is False:
        cmd += ["--no-stylecheck"]
    if payload.get("contcheck") is False:
        cmd += ["--no-contcheck"]
    if payload.get("violcheck") is False:
        cmd += ["--no-violcheck"]
    else:
        region = (payload.get("viol_region") or "general").strip().lower()
        if region in {"general", "low", "high", "metap"}:
            cmd += ["--viol-region", region]
    if output:
        cmd += ["-o", output]
    cmd += list(payload.get("inputs") or [])
    return cmd


def _prepare_env(row: dict[str, Any]) -> dict[str, str]:
    env = dict(os.environ)
    ffdir = resolve_ffmpeg_dir(str(row.get("ffmpeg_dir") or ""))
    # 仅使用项目 venv + 项目 vendor ffmpeg，不再挂外部 pylibs
    paths = [p for p in [ffdir, str(PROJECT_ROOT / ".venv" / "bin"), "/opt/homebrew/bin", "/usr/local/bin"] if p]
    env["PATH"] = os.pathsep.join(paths + [env.get("PATH", "")])
    env["PYTHONUNBUFFERED"] = "1"
    # 让引擎优先找到项目包（openpyxl/requests 来自当前 venv）
    env.pop("PYTHONPATH", None)
    base = resolve_cred(row.get("api_base_url"), "VIDEO_REVIEW_BASE_URL") or DEFAULT_BASE_URL
    key = resolve_cred(row.get("api_key"), "VIDEO_REVIEW_API_KEY") or ""
    model = resolve_cred(row.get("model_name"), "VIDEO_REVIEW_MODEL") or DEFAULT_MODEL
    env["DRAMA_BASE_URL"] = base
    env["DRAMA_MODEL"] = model
    if key:
        env["DRAMA_API_KEY"] = key
        env["DRAMA_API_KEYS"] = key
    return env


def _append_log(job_id: str, artifact: Path, line: str) -> None:
    with _job_lock:
        if _runtime.get("job_id") == job_id:
            logs = _runtime.setdefault("logs", [])
            logs.append(line)
            if len(logs) > 2000:
                del logs[:-1500]
    try:
        with (artifact / "run.log").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


def _run_job_thread(job_id: str, payload: dict[str, Any], artifact: Path) -> None:
    row = ensure_vr_settings()
    env = _prepare_env(row)
    out_xlsx = artifact / "质检报告.xlsx"
    cmd = _build_cmd(payload, output=str(out_xlsx))
    _append_log(job_id, artifact, "启动命令: " + " ".join(shlex.quote(c) for c in cmd))
    ffdir = resolve_ffmpeg_dir(str(row.get("ffmpeg_dir") or ""))
    if ffdir:
        _append_log(job_id, artifact, f"使用 ffmpeg 目录: {ffdir}")

    report_paths: list[str] = []
    pending_report = False
    code = 1
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(ENGINE_SCRIPT.parent),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except Exception as exc:  # noqa: BLE001
        execute(
            """
            UPDATE vr_jobs SET status='failed', error_summary=%s, finished_at=%s
            WHERE job_id=%s
            """,
            (f"无法启动检测进程: {exc}", _now(), job_id),
        )
        with _job_lock:
            _runtime["proc"] = None
            _runtime["job_id"] = None
        return

    with _job_lock:
        _runtime["proc"] = proc

    assert proc.stdout is not None
    for raw in iter(proc.stdout.readline, ""):
        line = raw.rstrip("\n")
        if not line:
            continue
        _append_log(job_id, artifact, line)
        if pending_report and line.strip().endswith(".xlsx"):
            rp = line.strip()
            if rp not in report_paths:
                report_paths.append(rp)
            pending_report = False
        if "报告已生成" in line:
            pending_report = True
            m = INLINE_REPORT_RE.search(line)
            if m:
                rp = m.group(1).strip()
                if rp not in report_paths:
                    report_paths.append(rp)
                pending_report = False

    proc.stdout.close()
    code = proc.wait()

    if out_xlsx.is_file() and str(out_xlsx) not in report_paths:
        report_paths.insert(0, str(out_xlsx))
    # 把源目录旁生成的报告也复制进产物目录
    copied: list[str] = []
    for i, rp in enumerate(report_paths):
        src = Path(rp)
        if not src.is_file():
            continue
        dest = artifact / src.name
        if src.resolve() != dest.resolve():
            try:
                shutil.copy2(src, dest)
                copied.append(str(dest))
            except Exception:  # noqa: BLE001
                copied.append(str(src))
        else:
            copied.append(str(dest))
    if not copied and out_xlsx.is_file():
        copied = [str(out_xlsx)]

    write_json(artifact / "meta.json", {"job_id": job_id, "exit_code": code, "reports": copied, "payload": payload})
    status = "success" if code == 0 else "failed"
    err = None if code == 0 else f"检测进程退出码 {code}"
    execute(
        """
        UPDATE vr_jobs
        SET status=%s, report_paths_json=%s, error_summary=%s, finished_at=%s
        WHERE job_id=%s
        """,
        (status, json.dumps(copied, ensure_ascii=False), err, _now(), job_id),
    )
    with _job_lock:
        _runtime["proc"] = None
        if _runtime.get("job_id") == job_id:
            _runtime["job_id"] = None


def start_job(payload: dict[str, Any]) -> dict[str, Any]:
    if not ENGINE_SCRIPT.is_file():
        raise RuntimeError(f"质检引擎缺失: {ENGINE_SCRIPT}")
    row = ensure_vr_settings()
    key = resolve_cred(row.get("api_key"), "VIDEO_REVIEW_API_KEY")
    if not key:
        raise RuntimeError("请先在「模块配置」填写视觉模型 API Key")
    ffdir = resolve_ffmpeg_dir(str(row.get("ffmpeg_dir") or ""))
    if not ffdir:
        raise RuntimeError(
            f"未找到项目内 ffmpeg。请将 ffmpeg/ffprobe 放到 "
            f"{VENDOR_FFMPEG_ROOT / _host_arch()} 或 pip install imageio-ffmpeg 后重试"
        )

    with _job_lock:
        if _runtime.get("proc") is not None and _runtime["proc"].poll() is None:
            raise RuntimeError("已有审核任务在运行，请先停止或等待完成")

    scan = scan_inputs(list(payload.get("inputs") or []))
    inputs = scan["valid"]
    if not inputs:
        raise RuntimeError("没有有效的视频路径（需为本机绝对路径）")
    payload = {**payload, "inputs": inputs}
    mode = payload.get("mode") or row.get("default_mode") or "balanced"
    if mode not in {"fast", "balanced", "low"}:
        mode = "balanced"
    payload["mode"] = mode
    if not (payload.get("lang") or "").strip():
        payload["lang"] = row.get("default_lang") or ""
    # 开关缺省走数据库配置
    for flag, col in (
        ("blooper", "default_blooper"),
        ("cncheck", "default_cncheck"),
        ("stylecheck", "default_stylecheck"),
        ("contcheck", "default_contcheck"),
        ("violcheck", "default_violcheck"),
    ):
        if flag not in payload:
            payload[flag] = _as_bool(row.get(col), True)
    if not payload.get("viol_region"):
        payload["viol_region"] = row.get("default_viol_region") or "general"

    job_id = uuid.uuid4().hex[:16]
    artifact = module_data_dir("tools", "video-review", "jobs") / job_id
    artifact.mkdir(parents=True, exist_ok=True)
    write_text(artifact / "run.log", "")
    summary = "；".join(inputs[:3]) + ("…" if len(inputs) > 3 else "")
    options = {
        "mode": mode,
        "lang": payload.get("lang") or "",
        "blooper": bool(payload.get("blooper", True)),
        "cncheck": bool(payload.get("cncheck", True)),
        "stylecheck": bool(payload.get("stylecheck", True)),
        "contcheck": bool(payload.get("contcheck", True)),
        "violcheck": bool(payload.get("violcheck", True)),
        "viol_region": payload.get("viol_region") or "general",
        "ffmpeg_dir": ffdir,
    }

    execute(
        """
        INSERT INTO vr_jobs
          (job_id, status, mode, lang, input_summary, inputs_json, options_json,
           video_count, artifact_dir, report_paths_json, created_at)
        VALUES (%s, 'running', %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            job_id,
            mode,
            payload.get("lang") or "",
            summary,
            json.dumps(inputs, ensure_ascii=False),
            json.dumps(options, ensure_ascii=False),
            int(scan["count"]),
            str(artifact),
            "[]",
            _now(),
        ),
    )
    with _job_lock:
        _runtime["job_id"] = job_id
        _runtime["logs"] = []
        _runtime["proc"] = None

    t = threading.Thread(target=_run_job_thread, args=(job_id, payload, artifact), daemon=True)
    t.start()
    return {
        "ok": True,
        "job_id": job_id,
        "status": "running",
        "video_count": int(scan["count"]),
        "message": f"已启动审核 · {scan['count']} 个视频",
        "artifact_dir": str(artifact),
        "ffmpeg_dir": ffdir,
    }


def stop_job() -> dict[str, Any]:
    with _job_lock:
        proc = _runtime.get("proc")
        job_id = _runtime.get("job_id")
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            try:
                proc.send_signal(signal.SIGTERM)
            except Exception:  # noqa: BLE001
                pass
        if job_id:
            art = module_data_dir("tools", "video-review") / "jobs" / str(job_id)
            _append_log(str(job_id), art, "⏹ 已请求停止检测。")
    return {"ok": True}


def preview_report(job_id: str, *, idx: int = 0, sheet: int | str = 0, limit: int = 300) -> dict[str, Any]:
    """在平台内预览 Excel 报告（不打开外部 WPS/Office）。"""
    detail = get_job(job_id)
    paths = detail.get("report_paths") or []
    if idx < 0 or idx >= len(paths):
        raise RuntimeError("报告尚未生成")
    path = Path(str(paths[idx]))
    if not path.is_file():
        raise RuntimeError(f"报告文件不存在: {path.name}")
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("缺少 openpyxl，无法预览报告") from exc

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet_names = list(wb.sheetnames)
        if not sheet_names:
            raise RuntimeError("报告为空工作簿")
        if isinstance(sheet, str) and sheet.strip():
            name = sheet.strip()
            if name not in sheet_names:
                raise RuntimeError(f"工作表不存在: {name}")
            ws = wb[name]
            sheet_index = sheet_names.index(name)
        else:
            sheet_index = int(sheet or 0)
            if sheet_index < 0 or sheet_index >= len(sheet_names):
                sheet_index = 0
            ws = wb[sheet_names[sheet_index]]

        max_rows = max(1, min(int(limit or 300), 1000))
        headers: list[str] = []
        rows: list[list[Any]] = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            cells = [("" if c is None else c) for c in row]
            # 去掉尾部全空列
            while cells and (cells[-1] is None or str(cells[-1]).strip() == ""):
                cells.pop()
            if i == 0:
                headers = [str(c) if c is not None else f"列{j+1}" for j, c in enumerate(cells)]
                continue
            if not any(str(c).strip() for c in cells if c is not None):
                continue
            # 对齐列数
            if len(cells) < len(headers):
                cells = cells + [""] * (len(headers) - len(cells))
            rows.append([("" if c is None else c) for c in cells[: len(headers) or None]])
            if len(rows) >= max_rows:
                break
        if not headers and rows:
            width = max(len(r) for r in rows)
            headers = [f"列{i+1}" for i in range(width)]
        return {
            "ok": True,
            "job_id": job_id,
            "report_idx": idx,
            "filename": path.name,
            "sheet_names": sheet_names,
            "sheet_index": sheet_index,
            "sheet_name": sheet_names[sheet_index],
            "headers": headers,
            "rows": rows,
            "row_count": len(rows),
            "truncated": len(rows) >= max_rows,
            "report_count": len(paths),
        }
    finally:
        wb.close()


def meta() -> dict[str, Any]:
    settings = get_vr_settings_public()
    with _job_lock:
        active_id = _runtime.get("job_id")
        running = _runtime.get("proc") is not None and (
            _runtime["proc"].poll() is None if _runtime.get("proc") is not None else False
        )
    return {
        "ok": True,
        "feature": "video-review",
        "active_job_id": active_id if running else None,
        "jobs": list_jobs(limit=20),
        **{k: v for k, v in settings.items() if k != "ok"},
    }
