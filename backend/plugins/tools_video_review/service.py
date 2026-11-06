"""视频审核（短剧成片质检）服务。"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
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
from drama_runtime.slicer.process_control import (
    MediaExecutionCancelled,
    cleanup_orphan_media_processes,
    media_execution_context,
    run_media_process,
)

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.exchangetoken.ai/v1"
DEFAULT_MODEL = "gemini-3.5-flash-lite"


def model_locked() -> bool:
    """模型是否锁定不可改。默认锁定；仅当 VIDEO_REVIEW_LOCK_MODEL=0 时放开。"""
    raw = (os.environ.get("VIDEO_REVIEW_LOCK_MODEL") or "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".flv", ".wmv", ".ts", ".webm"}

# EvaDance 项目根：backend/plugins/tools_video_review/service.py → ../../..
PROJECT_ROOT = Path(__file__).resolve().parents[3]
ENGINE_SCRIPT = PROJECT_ROOT / "backend" / "integrations" / "video_review" / "check_dramas.py"
VENDOR_FFMPEG_ROOT = PROJECT_ROOT / "vendor" / "ffmpeg"

REPORT_RE = re.compile(r"报告已生成[:：]?\s*\n?\s*(.+\.xlsx)")
INLINE_REPORT_RE = re.compile(r"(/.+?\.xlsx)")

_job_lock = threading.Lock()
_submission_lock = threading.Lock()
# job_id -> {proc, logs}；支持多用户并发审核
_jobs: dict[str, dict[str, Any]] = {}


def max_concurrent_jobs() -> int:
    raw = (os.environ.get("VIDEO_REVIEW_MAX_CONCURRENT") or "4").strip()
    try:
        n = int(raw)
    except ValueError:
        n = 4
    # 局域网约 30 人并发：默认仍 4，可通过环境变量调到 ≤64
    return max(1, min(n, 64))


def video_review_execution_timeout_sec() -> float:
    """Hard deadline for one independent review-engine run."""
    try:
        value = float(os.environ.get("VIDEO_REVIEW_EXECUTION_TIMEOUT_SEC", "21600"))
    except ValueError:
        value = 21600.0
    return value if value > 0 else 21600.0


def runner_termination_grace_sec() -> float:
    try:
        value = float(os.environ.get("VIDEO_RUNNER_TERMINATION_GRACE_SEC", "15"))
    except ValueError:
        value = 15.0
    return value if value > 0 else 15.0


def runner_registry_dir() -> Path:
    return module_data_dir("tools", "video-review", "runner-processes")


def _engine_script() -> Path:
    """压测时可设 VIDEO_REVIEW_STUB_ENGINE=1，跳过真实 AI。"""
    flag = (os.environ.get("VIDEO_REVIEW_STUB_ENGINE") or "").strip().lower()
    if flag in {"1", "true", "yes", "on"}:
        stub = PROJECT_ROOT / "scripts" / "loadtest" / "stub_video_review_engine.py"
        if stub.is_file():
            return stub
    override = (os.environ.get("VIDEO_REVIEW_ENGINE_SCRIPT") or "").strip()
    if override:
        p = Path(override)
        if p.is_file():
            return p
    return ENGINE_SCRIPT


def _proc_alive(proc: Any) -> bool:
    return proc is not None and proc.poll() is None


def _detached_worker_enabled() -> bool:
    # Explicitly reversible pilot flag, to allow safe rollback on older RC2 clients.
    return os.getenv("VIDEO_REVIEW_DETACHED_RUNNER", "0").strip().lower() in {"1", "true", "yes", "on"}


def _sidecar_alive(job_id: str, artifact: Path) -> bool:
    """A PID is accepted only with a matching command and random job id."""
    if not re.fullmatch(r"[0-9a-f]{16}", job_id):
        return False
    try:
        pid = int((artifact / "sidecar.pid").read_text(encoding="ascii").strip())
        if pid <= 1:
            return False
        result = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "command="],
            text=True, capture_output=True, timeout=3, check=False,
        )
        cmd = result.stdout
        return result.returncode == 0 and "backend.plugins.tools_video_review.background_job" in cmd and job_id in cmd
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


class _SidecarHandle:
    def __init__(self, job_id: str, artifact: Path) -> None:
        self.job_id, self.artifact = job_id, artifact
        try:
            self.pid = int((artifact / "sidecar.pid").read_text(encoding="ascii"))
        except (OSError, ValueError):
            self.pid = 0

    def poll(self) -> int | None:
        return None if _sidecar_alive(self.job_id, self.artifact) else 1


def _spawn_review_sidecar(job_id: str, payload: dict[str, Any], artifact: Path):
    """Spawn a detached worker: closing Chrome or restarting uvicorn won't stop it."""
    artifact.chmod(0o700)
    payload_path = artifact / "payload.private.json"
    fd = os.open(payload_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False)
            fp.flush()
            os.fsync(fp.fileno())
        log_path = artifact / "sidecar.log"
        with log_path.open("a", encoding="utf-8") as log:
            log_path.chmod(0o600)
            proc = subprocess.Popen(
                [sys.executable, "-m", "backend.plugins.tools_video_review.background_job", job_id],
                cwd=str(PROJECT_ROOT),
                env=os.environ.copy(),
                stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True, close_fds=True,
            )
        return proc
    except Exception:
        payload_path.unlink(missing_ok=True)
        raise


def _running_ids_unlocked() -> list[str]:
    alive: list[str] = []
    dead: list[str] = []
    for jid, info in _jobs.items():
        proc = info.get("proc")
        if proc is None:
            # 已占位、子进程尚未挂上，仍计为占用槽位
            alive.append(jid)
        elif proc.poll() is None:
            alive.append(jid)
        else:
            dead.append(jid)
    for jid in dead:
        _jobs.pop(jid, None)
    return alive


def list_running_job_ids() -> list[str]:
    with _job_lock:
        return list(_running_ids_unlocked())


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
    """确保项目内产物 / vendor 目录存在。资源中心只展示 reports。"""
    module_data_dir("tools", "video-review", "jobs")
    module_data_dir("tools", "video-review", "uploads")
    module_data_dir("tools", "video-review", "reports")
    (VENDOR_FFMPEG_ROOT / _host_arch()).mkdir(parents=True, exist_ok=True)
    (VENDOR_FFMPEG_ROOT / "arm64").mkdir(parents=True, exist_ok=True)
    (VENDOR_FFMPEG_ROOT / "x86_64").mkdir(parents=True, exist_ok=True)


def reports_root() -> Path:
    """本机报告目录；可显式配置，默认保持历史客户端的项目内路径。"""
    configured = (os.environ.get("VIDEO_REVIEW_REPORTS_DIR") or "").strip()
    if not configured:
        return module_data_dir("tools", "video-review", "reports")
    path = Path(configured).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path = path.resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def uploads_root() -> Path:
    return module_data_dir("tools", "video-review", "uploads")


def jobs_root() -> Path:
    return module_data_dir("tools", "video-review", "jobs")


def _under(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _persist_reports(job_id: str, report_paths: list[str], *, mirror_to_selected_folder: bool = False) -> list[str]:
    """只把最终 xlsx 落到 data/tools/video-review/reports/日期/。"""
    day = datetime.now().strftime("%Y-%m-%d")
    dest_dir = reports_root() / day
    dest_dir.mkdir(parents=True, exist_ok=True)
    kept: list[str] = []
    seen: set[str] = set()
    for rp in report_paths:
        src = Path(str(rp))
        if not src.is_file() or src.suffix.lower() != ".xlsx":
            continue
        key = str(src.resolve())
        if key in seen:
            continue
        seen.add(key)
        name = src.name if src.name.startswith(job_id) else f"{job_id}_{src.name}"
        dest = dest_dir / name
        if dest.exists() and dest.resolve() != src.resolve():
            stem, suffix = dest.stem, dest.suffix
            n = 2
            while True:
                cand = dest.with_name(f"{stem}_{n}{suffix}")
                if not cand.exists():
                    dest = cand
                    break
                n += 1
        try:
            if src.resolve() != dest.resolve():
                shutil.copy2(src, dest)
        except Exception:  # noqa: BLE001
            logger.warning("复制报告失败 %s -> %s", src, dest, exc_info=True)
            continue
        if dest.is_file():
            kept.append(str(dest.resolve()))
            # Independently mirror to the selected directory; never change
            # the report path persisted in vr_jobs, or erase the EVA archive.
            if mirror_to_selected_folder:
                try:
                    from backend.plugins.tools_video_review.report_output import copy_to_custom_folder
                    copied = copy_to_custom_folder(dest, day=day)
                    if copied:
                        logger.info("本机指定目录已自动保存审核报告：%s", copied)
                except Exception:  # noqa: BLE001
                    logger.warning("外部报告输出目录不可用；内部原件已保留：%s", dest, exc_info=True)
    return kept


def _cleanup_job_inputs(payload: dict[str, Any]) -> None:
    """删除本次任务使用的 uploads 批次（资源区不保留上传视频）。"""
    root = uploads_root()
    for inp in payload.get("inputs") or []:
        p = Path(str(inp))
        if not _under(root, p):
            continue
        try:
            rel = p.resolve().relative_to(root.resolve())
            batch = root / rel.parts[0]
            if batch.is_dir():
                shutil.rmtree(batch, ignore_errors=True)
        except Exception:  # noqa: BLE001
            logger.debug("清理 upload 失败: %s", inp, exc_info=True)


def _cleanup_job_artifact(artifact: Path) -> None:
    """删除 jobs/<id> 工作目录（日志/临时文件不进资源中心）。"""
    try:
        if artifact.is_dir() and _under(jobs_root(), artifact):
            shutil.rmtree(artifact, ignore_errors=True)
    except Exception:  # noqa: BLE001
        logger.debug("清理 job 目录失败: %s", artifact, exc_info=True)


def prune_video_review_workspace(*, migrate_xlsx: bool = True) -> dict[str, int]:
    """
    启动时整理：迁移报告并清理临时目录；完整视频缓存按有效期保留。
    资源中心只保留 reports 下的质检报告。
    """
    ensure_project_dirs()
    moved = 0
    if migrate_xlsx:
        jr = jobs_root()
        if jr.is_dir():
            for xlsx in jr.rglob("*.xlsx"):
                if not xlsx.is_file():
                    continue
                job_id = xlsx.parent.name if xlsx.parent != jr else "legacy"
                kept = _persist_reports(job_id, [str(xlsx)])
                moved += len(kept)
    # 清空中间产物（运行中任务在重启后会 reap）
    cleared_uploads = 0
    ur = uploads_root()
    if ur.is_dir():
        for child in list(ur.iterdir()):
            from backend.integrations.video_review.page_materials import retain_cache
            if retain_cache(child): continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
                cleared_uploads += 1
            elif child.is_file():
                child.unlink(missing_ok=True)
                cleared_uploads += 1
    cleared_jobs = 0
    jr = jobs_root()
    if jr.is_dir():
        for child in list(jr.iterdir()):
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
                cleared_jobs += 1
            elif child.is_file():
                child.unlink(missing_ok=True)
                cleared_jobs += 1
    return {"moved_reports": moved, "cleared_uploads": cleared_uploads, "cleared_jobs": cleared_jobs}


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
        ("vr_jobs", "owner_user_id", "BIGINT UNSIGNED NULL"),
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
          model_name VARCHAR(128) NOT NULL DEFAULT 'gemini-3.5-flash-lite',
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
          owner_user_id BIGINT UNSIGNED NULL,
          created_at DATETIME NULL,
          finished_at DATETIME NULL,
          UNIQUE KEY uk_vr_jobs_job_id (job_id),
          KEY idx_vr_jobs_created (created_at),
          KEY idx_vr_jobs_owner (owner_user_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    _ensure_extra_columns()
    if not fetchone("SELECT id FROM vr_settings WHERE id = 1"):
        default_ff = ""  # FFmpeg resolution is local; never seed a workstation path into shared MySQL.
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
    ensure_project_ffmpeg()


def list_provider_models(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """从中转站 OpenAI 兼容接口 GET /models 拉取可选模型。"""
    import urllib.error
    import urllib.request

    row = ensure_vr_settings()
    base = (base_url if base_url is not None else None) or resolve_cred(
        row.get("api_base_url"), "VIDEO_REVIEW_BASE_URL"
    ) or DEFAULT_BASE_URL
    base = str(base).strip().rstrip("/")
    if not base:
        raise RuntimeError("请先填写 API Base URL")

    # 页面未改 key 时传掩码/空，沿用库内密钥
    key = pick_secret(api_key, row.get("api_key"), "VIDEO_REVIEW_API_KEY")
    if not key:
        key = resolve_cred(None, "VIDEO_REVIEW_API_KEY")
    if not key:
        raise RuntimeError("请先配置 API Key，再拉取模型列表")

    url = f"{base}/models"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": "EvaDance-video-review/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = getattr(resp, "status", 200)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
        except Exception:  # noqa: BLE001
            detail = str(exc)
        raise RuntimeError(f"拉取模型失败 HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接中转站: {exc.reason}") from exc

    if status >= 400:
        raise RuntimeError(f"拉取模型失败 HTTP {status}: {raw[:400]}")

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"中转站返回非 JSON: {raw[:200]}") from exc

    items: list[str] = []
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, list):
        for row_m in data:
            if isinstance(row_m, dict):
                mid = str(row_m.get("id") or row_m.get("model") or "").strip()
                if mid:
                    items.append(mid)
            elif isinstance(row_m, str) and row_m.strip():
                items.append(row_m.strip())
    elif isinstance(payload, dict) and isinstance(payload.get("models"), list):
        for row_m in payload["models"]:
            if isinstance(row_m, str) and row_m.strip():
                items.append(row_m.strip())
            elif isinstance(row_m, dict):
                mid = str(row_m.get("id") or row_m.get("name") or "").strip()
                if mid:
                    items.append(mid)

    # 去重保序
    seen: set[str] = set()
    uniq: list[str] = []
    for m in items:
        if m not in seen:
            seen.add(m)
            uniq.append(m)
    uniq.sort(key=lambda s: s.lower())

    current = str(row.get("model_name") or DEFAULT_MODEL).strip()
    return {
        "ok": True,
        "base_url": base,
        "count": len(uniq),
        "items": uniq,
        "current": current,
    }


def ensure_vr_settings() -> dict[str, Any]:
    _ensure_tables()
    return fetchone("SELECT * FROM vr_settings WHERE id = 1") or {}


def get_vr_settings_public() -> dict[str, Any]:
    row = dict(ensure_vr_settings())
    for column, variable in (("api_key", "VIDEO_REVIEW_API_KEY"), ("api_base_url", "VIDEO_REVIEW_BASE_URL"),
                             ("model_name", "VIDEO_REVIEW_MODEL")):
        row[column] = resolve_cred(row.get(column), variable)
    key = public_secret_fields(row.get("api_key"))
    ffdir = resolve_ffmpeg_dir(row.get("ffmpeg_dir") or "")
    return {
        "ok": True,
        "api_base_url": row.get("api_base_url") or DEFAULT_BASE_URL,
        "api_key_masked": key["masked"] or SECRET_PLACEHOLDER,
        "has_api_key": bool(key["has_secret"]),
        "api_ready": bool(key["has_secret"]),
        "missing_config": [] if key["has_secret"] else ["API Key（请管理员补充公司共享配置）"],
        "configuration_scope": "company",
        "model_name": row.get("model_name") or DEFAULT_MODEL,
        "model_locked": model_locked(),
        "ffmpeg_dir": row.get("ffmpeg_dir") or "",
        "ffmpeg_resolved": ffdir,
        "default_lang": row.get("default_lang") or "",
        "default_mode": row.get("default_mode") or "balanced",
        "default_blooper": _as_bool(row.get("default_blooper"), True),
        "default_cncheck": _as_bool(row.get("default_cncheck"), True),
        "default_stylecheck": _as_bool(row.get("default_stylecheck"), True),
        "default_contcheck": _as_bool(row.get("default_contcheck"), True),
        "default_violcheck": _as_bool(row.get("default_violcheck"), True),
        "default_viol_region": row.get("default_viol_region") or "general",
        "supported_viol_regions": ["general", "low", "high", "metap", "youtube_channel"],
        "ffmpeg_available": bool(ffdir),
        "engine_ready": ENGINE_SCRIPT.is_file(),
        "project_root": str(PROJECT_ROOT),
        "artifact_root": str(reports_root()),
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
    # 锁定时忽略任何对 model_name 的修改（含管理员页面/API）
    if model_locked():
        model = row.get("model_name") or DEFAULT_MODEL
    else:
        model = model_name if model_name is not None else (row.get("model_name") or DEFAULT_MODEL)
    ffdir = ffmpeg_dir if ffmpeg_dir is not None else (row.get("ffmpeg_dir") or "")
    lang = default_lang if default_lang is not None else (row.get("default_lang") or "")
    mode = default_mode if default_mode is not None else (row.get("default_mode") or "balanced")
    if mode not in {"turbo", "fast", "balanced", "low"}:
        mode = "balanced"
    region = (
        default_viol_region
        if default_viol_region is not None
        else (row.get("default_viol_region") or "general")
    )
    if region not in {"general", "low", "high", "metap", "youtube_channel"}:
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
    # Prefer this Mac's native pair, never another workstation's database path.
    cands: list[Path] = []
    local = (os.environ.get("VIDEO_REVIEW_FFMPEG_DIR") or "").strip()
    if local:
        p = Path(local).expanduser()
        cands.append(p if p.is_absolute() else PROJECT_ROOT / p)
    arch = _host_arch()
    cands.append(VENDOR_FFMPEG_ROOT / arch)
    found = shutil.which("ffmpeg")
    if found:
        cands.append(Path(found).parent)
    cands.extend([Path("/opt/homebrew/bin") if arch == "arm64" else Path("/usr/local/bin"),
                  Path("/usr/local/bin") if arch == "arm64" else Path("/opt/homebrew/bin")])
    text = (configured or "").strip()
    if text:
        p = Path(text)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        cands.append(p)
    for d in cands:
        if all((d / name).is_file() and os.access(d / name, os.X_OK) for name in ("ffmpeg", "ffprobe")):
            return str(d.resolve())
    fallback = ensure_project_ffmpeg()
    if fallback and all((Path(fallback) / name).is_file() and os.access(Path(fallback) / name, os.X_OK)
                        for name in ("ffmpeg", "ffprobe")):
        return fallback
    return ""


def collect_video_count(inputs: list[str]) -> int:
    n = 0
    for inp in inputs:
        if _is_http_url(inp):
            n += 1
            continue
        p = Path(inp)
        if p.is_dir():
            for f in p.rglob("*"):
                if f.is_file() and f.suffix.lower() in VIDEO_EXTS:
                    n += 1
        elif p.is_file() and p.suffix.lower() in VIDEO_EXTS:
            n += 1
    return n


def _is_http_url(value: str) -> bool:
    v = (value or "").strip().lower()
    return v.startswith("http://") or v.startswith("https://")


def _safe_name_from_url(url: str, idx: int = 0) -> str:
    try:
        from urllib.parse import unquote, urlparse

        path = unquote(urlparse(url).path or "")
        name = Path(path).name or f"video_{idx + 1}.mp4"
    except Exception:  # noqa: BLE001
        name = f"video_{idx + 1}.mp4"
    name = _safe_upload_name(name)
    if Path(name).suffix.lower() not in VIDEO_EXTS:
        name = f"{name}.mp4"
    return name


def _normalize_url_names(raw: Any) -> dict[str, str]:
    """url → 展示文件名；清洗非法路径字符。"""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        url = str(k or "").strip()
        name = str(v or "").strip()
        if not url or not name or name.lower().startswith(("http://", "https://")):
            continue
        safe = _safe_upload_name(name)
        if Path(safe).suffix.lower() not in VIDEO_EXTS:
            safe = f"{safe}.mp4"
        out[url] = safe[:180]
        from backend.integrations.video_review.material_identity import canonical_url
        clean=canonical_url(url)
        if clean:out.setdefault(clean,safe[:180])
    return out


def _download_url_to(url: str, dest: Path, *, headers: dict[str, str] | None = None) -> None:
    """将 http(s) 视频拉到本地临时文件（任务级，不进素材库）。默认直连，避开 Clash 等本地代理。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    limit = max_upload_bytes()
    req_headers = {
        "User-Agent": "EvaDance-VideoReview/1.0",
        **(headers or {}),
    }
    try:
        from backend.integrations.direct_session import direct_session

        session = direct_session()
        with session.get(url, headers=req_headers, stream=True, timeout=120) as resp:
            if resp.status_code >= 400:
                raise RuntimeError(f"下载失败 HTTP {resp.status_code}：{url[:120]}")
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype or "application/json" in ctype:
                raise RuntimeError("链接返回的是网页/接口，不是视频文件")
            size = 0
            with dest.open("wb") as out:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > limit:
                        raise RuntimeError(
                            f"在线拉取超过上限 {limit // (1024 * 1024)} MB"
                        )
                    out.write(chunk)
    except RuntimeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"下载失败：{exc}") from exc
    if not dest.is_file() or dest.stat().st_size < 1024:
        raise RuntimeError("下载内容过小，可能不是有效视频")


def materialize_inputs(
    raw_inputs: list[str],
    *,
    inbox: Path,
    url_headers: dict[str, str] | None = None,
    url_names: dict[str, str] | None = None,
    input_bindings: dict[str,str] | None = None,
    prepared_inputs: dict[str,str] | None = None,
) -> tuple[list[str], list[str]]:
    """
    把 inputs 变成引擎可读路径。
    - 本地路径：原样保留
    - http(s)：默认原样交给引擎，由 ffmpeg 按需 Range 抽帧（不整包落盘）
    - VIDEO_REVIEW_FORCE_DOWNLOAD=1 时仍整包下载到 inbox（兼容旧行为）
    - 每条 URL 都检查；不静默丢弃选择项
    """
    force_dl = (os.environ.get("VIDEO_REVIEW_FORCE_DOWNLOAD") or "").strip().lower() in {
        "1", "true", "yes", "on",
    }
    names = url_names or {}
    valid: list[str] = []
    invalid: list[str] = []
    inbox.mkdir(parents=True, exist_ok=True)
    # Checking URLs serially could take 40 * 20 seconds while the browser
    # waits for /start. Probe concurrently with a strict worker cap, keeping
    # input/report order unchanged and rejecting every failed URL as before.
    probe_results: dict[str, Exception | None] = {}
    if not force_dl:
        from concurrent.futures import ThreadPoolExecutor
        probe_urls = list(dict.fromkeys(
            str(v or "").strip().strip("'\\\"") for v in raw_inputs
            if _is_http_url(str(v or "").strip().strip("'\\\""))
        ))
        def check_url(href: str):
            try:
                _probe_remote_url(href, headers=url_headers)
                return href, None
            except Exception as exc:
                return href, exc
        if probe_urls:
            with ThreadPoolExecutor(max_workers=min(8, len(probe_urls))) as pool:
                probe_results = dict(pool.map(check_url, probe_urls))
    url_i = 0
    for item in raw_inputs:
        count_before=len(valid)
        p = str(item or "").strip().strip("'\"")
        if not p:
            continue
        if _is_http_url(p):
            from backend.integrations.video_review.material_identity import canonical_url
            prepared = (prepared_inputs or {}).get(canonical_url(p))
            if prepared:
                # Copy verified bytes into this job so receipt reuse/parallel jobs cannot delete each other.
                dest = inbox / (str(url_i) + Path(prepared).suffix)
                shutil.copy2(prepared, dest)
                valid.append(str(dest.resolve()))
                if input_bindings is not None: input_bindings[canonical_url(p)] = valid[-1]
                url_i += 1
                continue
            if force_dl:
                try:
                    name = names.get(p) or _safe_name_from_url(p, url_i)
                    dest = inbox / name
                    if dest.exists():
                        dest = inbox / f"{dest.stem}_{url_i}{dest.suffix}"
                    _download_url_to(p, dest, headers=url_headers)
                    valid.append(str(dest.resolve()))
                    url_i += 1
                except Exception as exc:  # noqa: BLE001
                    invalid.append(f"{p} ({exc})")
            else:
                # 默认不整包下载：先探测可达，再交给引擎 ffmpeg Range 抽帧
                try:
                    if probe_results.get(p):
                        raise probe_results[p]
                    valid.append(p)
                except Exception as exc:  # noqa: BLE001
                    if isinstance(exc, TransientVideoNetworkError):
                        name = names.get(p) or _safe_name_from_url(p, url_i)
                        invalid.append(f"{name}：{exc}")
                    else:
                        invalid.append(f"{p} ({exc})")
            if input_bindings is not None and len(valid)>count_before:
                from backend.integrations.video_review.material_identity import canonical_url
                input_bindings[canonical_url(p) or p]=valid[-1]
            continue
        path = Path(p)
        if path.exists():
            valid.append(str(path.resolve()))
        else:
            invalid.append(p)
    return valid, invalid


class TransientVideoNetworkError(RuntimeError):
    """Transient CDN reachability failure: the paid video review has NOT started."""


def _probe_remote_url(url: str, *, headers: dict[str, str] | None = None) -> None:
    """Small Range probe; retry only transient DNS/TCP/read errors.

    Each paid batch still requires a successful real video response for every
    URL. No retries for 403/404, HTML/JSON, or invalid video data. Retries
    never submit work to the model and never bypass XMP identity checks.
    """
    import requests
    import time
    from urllib.parse import urlparse
    from backend.integrations.direct_session import direct_session

    host = (urlparse(url).hostname or "").strip()
    if not host:
        raise RuntimeError("视频域名无效，未启动审核")
    req_headers = {
        "User-Agent": "EvaDance-VideoReview/1.6",
        "Range": "bytes=0-1023",
        **(headers or {}),
    }
    max_attempts = 3
    for attempt in range(max_attempts):
        try:
            # requests performs DNS lookups itself. Avoid a redundant,
            # un-retried socket.getaddrinfo that can fail on corporate DNS
            # for a moment even when the actual GET would succeed.
            with direct_session() as session:
                with session.get(
                    url, headers=req_headers, stream=True, timeout=(4, 7),
                ) as resp:
                    if resp.status_code >= 400:
                        raise RuntimeError(f"视频服务器拒绝访问 HTTP {resp.status_code}（未启动审核）")
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    if "text/html" in ctype or "application/json" in ctype:
                        raise RuntimeError("链接返回网页/接口数据，不是视频（未启动审核）")
                    prefix = next(resp.iter_content(chunk_size=1024), b"")
                    if not prefix or prefix.lstrip().lower().startswith(
                        (b"<!doctype", b"<html", b"{", b"["),
                    ):
                        raise RuntimeError("链接没有返回视频数据，未启动审核")
            return
        except requests.exceptions.SSLError as exc:
            raise RuntimeError("视频站 TLS 证书或安全连接异常，未启动审核") from exc
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            if attempt + 1 < max_attempts:
                time.sleep((0.35, 0.8)[attempt])
                continue
            desc = str(exc).lower()
            dns = any(x in desc for x in (
                "nameresolutionerror", "failed to resolve",
                "name or service not known", "nodename nor servname",
                "temporary failure in name resolution", "getaddrinfo failed",
            ))
            reason = "视频 CDN 域名解析暂时失败" if dns else "视频 CDN 网络连接暂时失败"
            raise TransientVideoNetworkError(
                f"{reason}（已自动尝试 {max_attempts} 次，本批未启动审核；"
                "已提交任务不受影响，请确认网络后继续剩余队列）"
            ) from exc
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"视频链接预检失败（{type(exc).__name__}），未启动审核") from exc


def scan_inputs(raw_inputs: list[str]) -> dict[str, Any]:
    cleaned: list[str] = []
    bad: list[str] = []
    for item in raw_inputs:
        p = str(item or "").strip().strip("'\"")
        if not p:
            continue
        if _is_http_url(p) or Path(p).exists():
            cleaned.append(p)
        else:
            bad.append(p)
    return {
        "ok": True,
        "count": collect_video_count(cleaned),
        "valid": cleaned,
        "invalid": bad,
        "note": "http(s) 直链由服务端 ffmpeg 按需抽帧",
    }


def _safe_upload_name(name: str) -> str:
    text = re.sub(r"[^\w.\-一-龥]+", "_", (name or "video").strip())
    return (text[:180] or "video").strip("._") or "video"


def _safe_relpath(rel: str) -> Path:
    """将浏览器相对路径规范到上传目录内，防止路径穿越。"""
    raw = (rel or "video.bin").replace("\\", "/").strip().lstrip("/")
    parts: list[str] = []
    for part in Path(raw).parts:
        if part in ("", ".", ".."):
            continue
        parts.append(_safe_upload_name(part))
    if not parts:
        parts = ["video.bin"]
    return Path(*parts)


def max_upload_bytes() -> int:
    raw = (os.environ.get("VIDEO_REVIEW_MAX_UPLOAD_MB") or "8192").strip()
    try:
        mb = int(raw)
    except ValueError:
        mb = 8192
    return max(1, mb) * 1024 * 1024


async def save_uploaded_videos(
    files: list[Any],
    relpaths: list[str] | None = None,
) -> dict[str, Any]:
    """接收浏览器 multipart 上传，写入服务端 uploads/{batch_id}/，任意客户端可用。"""
    if not files:
        raise RuntimeError("未收到上传文件")
    rels = list(relpaths or [])
    batch_id = uuid.uuid4().hex[:16]
    batch_dir = module_data_dir("tools", "video-review", "uploads") / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)
    limit = max_upload_bytes()
    saved: list[dict[str, Any]] = []
    skipped: list[str] = []

    for idx, upload in enumerate(files):
        filename = getattr(upload, "filename", None) or f"video_{idx + 1}.bin"
        rel = rels[idx] if idx < len(rels) and str(rels[idx] or "").strip() else filename
        rel_path = _safe_relpath(str(rel))
        if rel_path.suffix.lower() not in VIDEO_EXTS:
            skipped.append(str(rel_path))
            # 仍尝试关闭流，避免占用连接
            try:
                await upload.close()
            except Exception:  # noqa: BLE001
                pass
            continue

        dest = batch_dir / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        # 同名冲突时加序号
        if dest.exists():
            stem, suffix = dest.stem, dest.suffix
            n = 2
            while True:
                cand = dest.with_name(f"{stem}_{n}{suffix}")
                if not cand.exists():
                    dest = cand
                    break
                n += 1

        size = 0
        try:
            with dest.open("wb") as out:
                while True:
                    chunk = await upload.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > limit:
                        raise RuntimeError(
                            f"单文件超过上限 {limit // (1024 * 1024)} MB："
                            f"{rel_path.name}（可用 VIDEO_REVIEW_MAX_UPLOAD_MB 调整）"
                        )
                    out.write(chunk)
        except Exception:
            if dest.exists():
                try:
                    dest.unlink()
                except OSError:
                    pass
            raise
        finally:
            try:
                await upload.close()
            except Exception:  # noqa: BLE001
                pass

        if size <= 0:
            if dest.exists():
                dest.unlink(missing_ok=True)
            skipped.append(str(rel_path))
            continue

        saved.append(
            {
                "name": dest.name,
                "relpath": str(dest.relative_to(batch_dir)),
                "path": str(dest.resolve()),
                "size": size,
            }
        )

    if not saved:
        # 空批次清理
        try:
            shutil.rmtree(batch_dir, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass
        tip = "、".join(skipped[:5])
        raise RuntimeError(
            "没有可保存的视频文件"
            + (f"（已跳过：{tip}）" if tip else "")
            + f"。支持格式：{', '.join(sorted(VIDEO_EXTS))}"
        )

    return {
        "ok": True,
        "batch_id": batch_id,
        "batch_dir": str(batch_dir.resolve()),
        "count": len(saved),
        "files": saved,
        "skipped": skipped,
        "max_upload_mb": limit // (1024 * 1024),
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


def list_jobs(
    limit: int = 30,
    *,
    owner_user_id: int | None = None,
) -> list[dict[str, Any]]:
    """近期任务按账号隔离：只返回当前用户自己的任务。"""
    _ensure_tables()
    lim = max(1, min(100, int(limit or 30)))
    if owner_user_id is None:
        rows = fetchall("SELECT * FROM vr_jobs ORDER BY id DESC LIMIT %s", (lim,)) or []
    else:
        rows = (
            fetchall(
                "SELECT * FROM vr_jobs WHERE owner_user_id=%s ORDER BY id DESC LIMIT %s",
                (int(owner_user_id), lim),
            )
            or []
        )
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
                "owner_user_id": r.get("owner_user_id"),
                "created_at": str(r.get("created_at") or "") or None,
                "finished_at": str(r.get("finished_at") or "") or None,
            }
        )
    return out


def purge_loadtest_jobs() -> int:
    """清理压测 stub 任务（input/路径含 loadtest、tiny.mp4）。"""
    _ensure_tables()
    rows = (
        fetchall(
            """
            SELECT job_id, artifact_dir FROM vr_jobs
            WHERE input_summary LIKE %s
               OR input_summary LIKE %s
               OR artifact_dir LIKE %s
            """,
            ("%loadtest%", "%tiny.mp4%", "%/scripts/loadtest%"),
        )
        or []
    )
    n = 0
    for r in rows:
        jid = str(r.get("job_id") or "")
        art = Path(str(r.get("artifact_dir") or ""))
        execute("DELETE FROM vr_jobs WHERE job_id=%s", (jid,))
        if art.is_dir():
            shutil.rmtree(art, ignore_errors=True)
        n += 1
    return n


def get_job_materials(job_id: str) -> list[dict]:
    """Use the existing durable submission snapshot after temporary job files are pruned."""
    from backend.db import db_conn
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT options_json FROM vr_jobs WHERE job_id=%s', (job_id,))
        row=cur.fetchone()
    options = json.loads((row or {}).get('options_json') or '{}')
    materials = options.get('materials') or []
    if not isinstance(materials, list): raise ValueError('任务素材身份快照损坏')
    return materials


def _reconcile_local_review_state(row: dict[str, Any]) -> dict[str, Any]:
    """Fail a vanished LOCAL detached process, not somebody else's VPN job.

    This is on-demand reconciliation and not an automatic AI resubmission.
    It keeps the browser's progress from staying green indefinitely after a
    worker dies. Never infer ownership from the shared MySQL record alone.
    """
    if row.get("status") != "running":
        return row
    jid = str(row.get("job_id") or "")
    artifact_text = str(row.get("artifact_dir") or "")
    if not re.fullmatch(r"[0-9a-f]{16}", jid) or not artifact_text:
        return row
    artifact = Path(artifact_text)
    if not artifact.is_dir() or not _under(jobs_root(), artifact):
        return row
    if jid in list_running_job_ids() or _sidecar_alive(jid, artifact):
        return row
    created = row.get("created_at")
    if not isinstance(created, datetime) or (datetime.now() - created).total_seconds() < 90:
        return row
    summary = "审核执行进程已退出，已保留任务记录；请在任务历史中核查结果"
    execute("UPDATE vr_jobs SET status='failed', error_summary=%s, finished_at=%s "
            "WHERE job_id=%s AND status='running'", (summary, _now(), jid))
    return {**row, "status": "failed", "error_summary": summary}


def get_job_status(job_id: str) -> dict[str, Any]:
    # Lightweight polling never runs schema migrations or reads 400 log lines.
    row = fetchone(
        "SELECT job_id, status, owner_user_id, artifact_dir, created_at "
        "FROM vr_jobs WHERE job_id=%s", (job_id,))
    if not row:
        raise RuntimeError(f"任务不存在: {job_id}")
    row = _reconcile_local_review_state(row)
    return {"ok": True, "job_id": row["job_id"],
            "status": row["status"], "owner_user_id": row.get("owner_user_id")}


def get_job(job_id: str) -> dict[str, Any]:
    _ensure_tables()
    row = fetchone("SELECT * FROM vr_jobs WHERE job_id=%s", (job_id,))
    if not row:
        raise RuntimeError(f"任务不存在: {job_id}")
    row = _reconcile_local_review_state(row)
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
        info = _jobs.get(job_id)
        active = bool(
            info is not None
            and (info.get("proc") is None or _proc_alive(info.get("proc")))
        )
        if info is not None:
            mem = list(info.get("logs") or [])
            if mem:
                logs = mem[-400:]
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
        "owner_user_id": row.get("owner_user_id"),
        "created_at": str(row.get("created_at") or "") or None,
        "finished_at": str(row.get("finished_at") or "") or None,
        "logs": logs,
        "active": active,
        "review_version": (json.loads(row.get("options_json") or "{}") or {}).get("review_version"),
    }


def reap_stale_running_jobs() -> int:
    """Recover surviving local sidecars; never fail jobs owned by another host.

    All coworker machines share central MySQL, but their local upload/artifact
    directories are not shared. A Mac mini backend restart must not mark a
    coworker's VPN task failed merely because its process is not on the mini.
    """
    recover_orphan_runners()
    _ensure_tables()
    rows = fetchall("SELECT job_id, artifact_dir, created_at FROM vr_jobs WHERE status='running'") or []
    n = 0
    running = set(list_running_job_ids())
    local_root = jobs_root()
    for row in rows:
        jid = str(row.get("job_id") or "")
        if jid in running:
            continue
        artifact = Path(str(row.get("artifact_dir") or ""))
        # This backend must not manipulate another computer's review jobs.
        # A foreign workstation may have the same checkout path text but
        # cannot create this job's random local artifact on this host.
        if not artifact.is_dir() or not _under(local_root, artifact):
            continue
        if _sidecar_alive(jid, artifact):
            with _job_lock:
                _jobs[jid] = {
                    "proc": _SidecarHandle(jid, artifact),
                    "thread": None,
                    "cancel_event": threading.Event(),
                    "logs": [],
                }
            continue
        created = row.get("created_at")
        if isinstance(created, datetime) and (datetime.now() - created).total_seconds() < 90:
            # The detached process can be starting while API startup races.
            continue
        execute(
            "UPDATE vr_jobs SET status='failed', error_summary=%s, finished_at=%s "
            "WHERE job_id=%s AND status='running'",
            ("审核执行进程已退出；原任务和报告证据已保留，请核查后再重试", _now(), jid),
        )
        n += 1
    return n


def _build_cmd(payload: dict[str, Any], *, output: str) -> list[str]:
    cmd = [sys.executable or "python3", str(_engine_script())]
    mode = payload.get("mode") or "balanced"
    if mode == "turbo":
        cmd += [
            "--turbo",
            "--pip-frames", str(payload.get("pip_frames", 2)),
            "--workers", str(payload.get("workers", 10)),
            "--frame-workers", str(payload.get("frame_workers", 10)),
            "--frame-scale", str(payload.get("frame_scale", 512)),
        ]
    elif mode == "fast":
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
        if region in {"general", "low", "high", "metap", "youtube_channel"}:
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
    # CDN 抽帧直连由引擎内 _media_env() 单独处理；此处保留代理供视觉 API 使用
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
        info = _jobs.get(job_id)
        if info is not None:
            logs = info.setdefault("logs", [])
            logs.append(line)
            if len(logs) > 2000:
                del logs[:-1500]
    try:
        with (artifact / "run.log").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


def _run_runner_process(
    command: list[str],
    *,
    job_id: str,
    project_id: str | None,
    artifact: Path,
    env: dict[str, str],
    output_path: Path | str | None,
    line_callback: Any,
) -> subprocess.CompletedProcess[str]:
    with _job_lock:
        info = _jobs.get(job_id) or {}
        cancel_event = info.get("cancel_event")
        deadline = info.get("deadline_monotonic")

    def set_process(proc: subprocess.Popen[str] | None) -> None:
        with _job_lock:
            if job_id in _jobs:
                _jobs[job_id]["proc"] = proc

    token = media_execution_context.set(
        {
            "service": "video-review-runner",
            "runner_type": "video_review",
            "job_id": job_id,
            "project_id": project_id,
            "cancel_check": lambda: (
                (isinstance(cancel_event, threading.Event) and cancel_event.is_set())
                or (artifact / ".cancel-requested").is_file()
            ),
            "registry_dir": runner_registry_dir(),
            "deadline_monotonic": deadline,
        }
    )
    try:
        return run_media_process(
            command,
            timeout_sec=video_review_execution_timeout_sec(),
            termination_grace_sec=runner_termination_grace_sec(),
            operation="video_review",
            output_path=output_path,
            cwd=_engine_script().parent,
            env=env,
            output_line_callback=line_callback,
            process_callback=set_process,
        )
    finally:
        media_execution_context.reset(token)


def _run_job_thread(job_id: str, payload: dict[str, Any], artifact: Path) -> None:
    """Contain initialization/finalization failures as well as runner failures."""
    try:
        _run_job_thread_impl(job_id, payload, artifact)
    except Exception as exc:  # Initialization or persistence can fail outside the runner.
        logger.exception("video review task lifecycle failed job=%s", job_id)
        summary = f"审核任务初始化或结果保存失败（{type(exc).__name__}），请检查本机任务日志"
        # Keep artifacts for diagnosis/recovery; never delete a report when persistence fails.
        try:
            _append_log(job_id, artifact, summary)
            write_json(artifact / "failure.json", {"job_id": job_id, "status": "failed", "error_summary": summary})
        except Exception:
            logger.exception("video review failure evidence write failed job=%s", job_id)
        try:
            execute(
                "UPDATE vr_jobs SET status='failed', error_summary=%s, finished_at=%s WHERE job_id=%s",
                (summary, _now(), job_id),
            )
        except Exception:
            logger.exception("video review failure status write failed job=%s", job_id)
    finally:
        with _job_lock:
            _jobs.pop(job_id, None)


def _run_job_thread_impl(job_id: str, payload: dict[str, Any], artifact: Path) -> None:
    row = ensure_vr_settings()
    env = _prepare_env(row)
    for inherited in ('DRAMA_TURBO','DRAMA_SOFT_CONTINUE','DRAMA_DISPLAY_NAMES','DRAMA_DISPLAY_NAMES_FILE','DRAMA_HTTP_HEADERS'):
        env.pop(inherited,None)
    env.pop("DRAMA_MATERIALS_FILE",None)  # Identity belongs to this job only.
    env["DRAMA_REVIEW_VERSION"] = payload.get("review_version", "")
    env["DRAMA_JOB_ID"] = job_id
    # 素材站 Cookie/Referer 交给 ffmpeg 按需抽帧（避免插件整包下载）
    uh = payload.get("url_headers")
    if isinstance(uh, dict) and uh:
        try:
            env["DRAMA_HTTP_HEADERS"] = json.dumps(
                {str(k): str(v) for k, v in uh.items() if str(k).strip() and str(v).strip()},
                ensure_ascii=False,
            )
        except Exception:  # noqa: BLE001
            pass
    # 展示名：优先任务目录 display_names.json
    dn = artifact / "display_names.json"
    if (artifact/'material_identities.json').is_file():env['DRAMA_MATERIALS_FILE']=str(artifact/'material_identities.json')
    if dn.is_file():
        env["DRAMA_DISPLAY_NAMES_FILE"] = str(dn)
    elif isinstance(payload.get("url_names"), dict) and payload.get("url_names"):
        try:
            env["DRAMA_DISPLAY_NAMES"] = json.dumps(payload["url_names"], ensure_ascii=False)
        except Exception:  # noqa: BLE001
            pass
    # 在线直链/广告素材：不因「缺续集字样」把总体判定打成异常
    if (
        payload.get("soft_continue")
        or payload.get("source_urls")
        or payload.get("urls")
        or any(_is_http_url(str(x)) for x in (payload.get("inputs") or []))
    ):
        env["DRAMA_SOFT_CONTINUE"] = "1"
    if (payload.get("mode") or "") == "turbo":
        env["DRAMA_TURBO"] = "1"
        env["DRAMA_SOFT_CONTINUE"] = "1"
    out_xlsx = artifact / "质检报告.xlsx"
    cmd = _build_cmd(payload, output=str(out_xlsx))
    _append_log(job_id, artifact, "启动命令: " + " ".join(shlex.quote(c) for c in cmd))
    ffdir = resolve_ffmpeg_dir(str(row.get("ffmpeg_dir") or ""))
    if ffdir:
        _append_log(job_id, artifact, f"使用 ffmpeg 目录: {ffdir}")

    report_paths: list[str] = []
    pending_report = False
    project_id = str(
        payload.get("project_id") or payload.get("drama_project_id") or payload.get("source_drama_project_id") or ""
    ) or None

    def on_line(line: str) -> None:
        nonlocal pending_report
        if not line:
            return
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

    try:
        if review_policy(payload, row)["review_version"] != payload.get("review_version"):
            raise RuntimeError("审核配置在提交后变化，已停止；请重新预览确认")
        result = _run_runner_process(
            cmd,
            job_id=job_id,
            project_id=project_id,
            artifact=artifact,
            env=env,
            output_path=out_xlsx,
            line_callback=on_line,
        )
        code = result.returncode
    except MediaExecutionCancelled as exc:
        logger.info("video review cancelled job=%s project=%s", job_id, project_id or "-")
        execute(
            """
            UPDATE vr_jobs SET status='cancelled', error_summary=%s, finished_at=%s
            WHERE job_id=%s
            """,
            (str(exc)[:500], _now(), job_id),
        )
        _append_log(job_id, artifact, f"已取消: {exc}")
        _cleanup_job_inputs(payload)
        _cleanup_job_artifact(artifact)
        with _job_lock:
            _jobs.pop(job_id, None)
        return
    except Exception as exc:  # noqa: BLE001
        logger.exception("video review runner failed job=%s project=%s", job_id, project_id or "-")
        execute(
            """
            UPDATE vr_jobs SET status='failed', error_summary=%s, finished_at=%s
            WHERE job_id=%s
            """,
            (str(exc)[:500], _now(), job_id),
        )
        _append_log(job_id, artifact, f"失败: {exc}")
        _cleanup_job_inputs(payload)
        _cleanup_job_artifact(artifact)
        with _job_lock:
            _jobs.pop(job_id, None)
        return

    if out_xlsx.is_file() and str(out_xlsx) not in report_paths:
        report_paths.insert(0, str(out_xlsx))
    # 多视频会写出多份 xlsx：扫任务目录，避免只留第一份
    try:
        for xlsx in artifact.rglob("*.xlsx"):
            if xlsx.is_file() and str(xlsx) not in report_paths:
                report_paths.append(str(xlsx))
    except Exception:  # noqa: BLE001
        pass
    # 仅持久化最终 xlsx 到 reports/；jobs 与 uploads 随后清理
    # Backend-owned automatic export: a configured local output directory
    # mirrors each completed report even if Chrome/Edge or its MV3 worker
    # sleeps before forwarding the optional UI checkbox.  No configured
    # destination means the canonical EVA archive is the only copy.
    keep_local = True
    kept = _persist_reports(job_id, report_paths, mirror_to_selected_folder=keep_local)
    if not kept and out_xlsx.is_file():
        kept = _persist_reports(job_id, [str(out_xlsx)], mirror_to_selected_folder=keep_local)

    write_json(
        artifact / "meta.json",
        {"job_id": job_id, "exit_code": code, "reports": kept, "payload": payload},
    )
    from backend.integrations.video_review.review_contract import report_outcome
    expected = len(payload.get("materials") or []) + collect_video_count([
        path for path in payload.get("inputs") or []
        if not any(m.get("input_path") == path for m in payload.get("materials") or [])])

    outcome = report_outcome(kept, expected, payload.get("review_version"))
    status = outcome["status"] if code == 0 else "failed"
    err = outcome["error_summary"] if code == 0 else f"检测进程退出码 {code}"
    execute(
        """
        UPDATE vr_jobs
        SET status=%s, report_paths_json=%s, error_summary=%s, finished_at=%s
        WHERE job_id=%s
        """,
        (status, json.dumps(kept, ensure_ascii=False), err, _now(), job_id),
    )
    try:
        from backend.plugins.tools_video_review import review_registry
        if review_registry.enabled():
            review_registry.finish(job_id, payload.get("materials") or [],
                                   payload.get("review_version", ""), kept, status)
    except Exception:
        logger.exception("XMP shared review registry completion failed job=%s", job_id)
    _cleanup_job_inputs(payload)
    _cleanup_job_artifact(artifact)
    with _job_lock:
        _jobs.pop(job_id, None)


def review_policy(options, row=None):
    from backend.integrations.video_review.review_contract import policy_version, CONTRACT_VERSION
    row = row or ensure_vr_settings()
    settings = dict(row, model=resolve_cred(row.get("model_name"), "VIDEO_REVIEW_MODEL") or DEFAULT_MODEL,
                    api_base=resolve_cred(row.get("api_base_url"), "VIDEO_REVIEW_BASE_URL") or DEFAULT_BASE_URL)
    return {"review_version": policy_version(settings, options, _engine_script()), "protocol_version": CONTRACT_VERSION}


class ReviewNotStarted(RuntimeError):
    """Preflight rejected before the worker could incur model costs."""


def start_job(payload: dict[str, Any]) -> dict[str, Any]:
    # Reserve the process slot through preflight and job registration.
    state = {'started': False}
    with _submission_lock:
        try: return _start_job(payload, submission_state=state)
        except Exception as exc:
            if not state['started']: raise ReviewNotStarted(str(exc)) from exc
            raise


def _start_job(payload: dict[str, Any], *, submission_state=None) -> dict[str, Any]:
    if payload.get("save_to_selected_folder"):
        from backend.plugins.tools_video_review.report_output import get_output_config
        destination = get_output_config()
        if not destination["configured"] or not destination["available"]:
            raise RuntimeError("当前 EVA 后端尚未设置可写的报告输出文件夹；请到 EVA 个人中心选择并保存，未启动审核模型")
    engine = _engine_script()
    if not engine.is_file():
        raise RuntimeError(f"质检引擎缺失: {engine}")
    row = ensure_vr_settings()
    stub = (os.environ.get("VIDEO_REVIEW_STUB_ENGINE") or "").strip().lower() in {
        "1", "true", "yes", "on",
    }
    key = resolve_cred(row.get("api_key"), "VIDEO_REVIEW_API_KEY")
    if not key and not stub:
        raise RuntimeError("缺少视觉模型 API Key，请管理员补充公司共享模块配置；同事无需单独填写")
    if not key and stub:
        key = "stub-key"
    ffdir = resolve_ffmpeg_dir(str(row.get("ffmpeg_dir") or ""))
    if not ffdir:
        raise RuntimeError(
            f"未找到项目内 ffmpeg。请将 ffmpeg/ffprobe 放到 "
            f"{VENDOR_FFMPEG_ROOT / _host_arch()} 或 pip install imageio-ffmpeg 后重试"
        )

    with _job_lock:
        running = _running_ids_unlocked()
        limit = max_concurrent_jobs()
        if len(running) >= limit:
            raise RuntimeError(
                f"已有 {len(running)} 个审核任务在运行（上限 {limit}）。"
                f"请稍后再试，或调高环境变量 VIDEO_REVIEW_MAX_CONCURRENT"
            )

    raw_inputs = list(payload.get("inputs") or []) + list(payload.get("urls") or [])
    from backend.integrations.video_review.material_identity import canonical_url
    raw_inputs = list(dict.fromkeys(canonical_url(x) or str(x).strip() for x in raw_inputs if str(x or "").strip()))
    if not raw_inputs:
        raise RuntimeError("没有视频：请粘贴 mp4 链接，或上传文件")

    mode = payload.get("mode") or row.get("default_mode") or "balanced"
    if mode not in {"turbo", "fast", "balanced", "low"}:
        mode = "balanced"
    payload["mode"] = mode
    if not (payload.get("lang") or "").strip():
        payload["lang"] = row.get("default_lang") or ""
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
    if payload["viol_region"] not in {"general", "low", "high", "metap", "youtube_channel"}:
        raise ValueError("不支持的审核标准，未启动审核模型")

    policy = review_policy(payload, row)
    if payload.get("review_version") and payload["review_version"] != policy["review_version"]:
        raise RuntimeError("审核规则或模型配置已变化，请重新预览后确认；未启动模型")
    payload["review_version"] = policy["review_version"]
    job_id = uuid.uuid4().hex[:16]
    artifact = module_data_dir("tools", "video-review", "jobs") / job_id
    artifact.mkdir(parents=True, exist_ok=True)
    inbox = artifact / "inbox"
    write_text(artifact / "run.log", "")

    url_headers: dict[str, str] = {}
    raw_headers = payload.get("url_headers")
    if isinstance(raw_headers, dict):
        for k, v in raw_headers.items():
            ks, vs = str(k or "").strip(), str(v or "").strip()
            if ks and vs and ks.lower() in {
                "cookie",
                "authorization",
                "referer",
                "user-agent",
                "origin",
            }:
                url_headers[ks] = vs

    url_names = _normalize_url_names(payload.get("url_names"))
    material_bindings={}
    inputs, bad = materialize_inputs(
        raw_inputs,
        inbox=inbox,
        url_headers=url_headers or None,
        url_names=url_names or None,
        input_bindings=material_bindings,
        prepared_inputs=payload.get("_prepared_inputs"),
    )
    if bad or not inputs:
        shutil.rmtree(artifact, ignore_errors=True)
        detail = "；".join(bad[:3]) if bad else "无有效输入"
        raise RuntimeError(f"无法开审：{detail}")

    # 展示名映射：供引擎报告「文件名」列使用（直链场景避免只显示 CDN basename）
    display_map: dict[str, str] = {}
    for src in raw_inputs:
        if src in url_names:
            display_map[src] = url_names[src]
    for p in inputs:
        if p in url_names:
            display_map[p] = url_names[p]
        elif _is_http_url(p) and p in display_map:
            pass
        elif not _is_http_url(p):
            # 本地上传文件已按素材名落盘时，basename 即展示名
            display_map[p] = Path(p).name
    if display_map:
        write_json(artifact / "display_names.json", display_map)

    from backend.integrations.video_review.material_identity import canonical_url
    identities=[]
    for record in payload.get('materials') or []:
        source=canonical_url(record.get('video_url'))
        actual=material_bindings.get(source)
        if not actual:raise RuntimeError('素材与实际审核输入未能逐项对应，已停止提交')
        identities.append(dict(record,input_path=actual))
    if identities:write_json(artifact/'material_identities.json',identities)

    payload = {**payload, "inputs": inputs, "ephemeral": True, "url_names": url_names, "materials": identities}
    summary_bits = []
    for p in inputs[:3]:
        label = display_map.get(p) or (Path(p).name if not _is_http_url(p) else Path(p).name)
        summary_bits.append(label or "video")
    # 保留原始 url 摘要便于识别
    url_raw = [x for x in raw_inputs if _is_http_url(x)]
    if url_raw:
        bits = [url_names.get(u) or Path(u).name or u for u in url_raw[:3]]
        summary = "在线 · " + "；".join(bits)
        if len(url_raw) > 3:
            summary += "…"
    else:
        summary = "；".join(summary_bits) + ("…" if len(inputs) > 3 else "")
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
        "ephemeral": True,
        "stream_urls": bool(url_raw),
        "source_urls": url_raw[:20],
        "url_names": url_names,
        "materials": identities,
        "review_version": payload["review_version"],
    }

    owner_user_id = payload.get("owner_user_id")
    try:
        owner_user_id = int(owner_user_id) if owner_user_id is not None else None
    except (TypeError, ValueError):
        owner_user_id = None

    options_json=json.dumps(options,ensure_ascii=False)
    if len(options_json.encode('utf-8'))>60000:
        raise RuntimeError('任务素材快照过大，请分成更小批次；未启动审核且未修改数据库结构')
    from backend.plugins.tools_video_review import review_registry
    official_identities = [m for m in identities if review_registry.official(m)]
    reserved = False
    if official_identities and review_registry.enabled():
        review_registry.reserve(official_identities, payload["review_version"],
                                job_id, owner_user_id)
        reserved = True
    try:
        execute(
        """
        INSERT INTO vr_jobs
          (job_id, status, mode, lang, input_summary, inputs_json, options_json,
           video_count, artifact_dir, report_paths_json, owner_user_id, created_at)
        VALUES (%s, 'running', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            job_id,
            mode,
            payload.get("lang") or "",
            summary,
            json.dumps(inputs, ensure_ascii=False),
            options_json,
            len(identities) + collect_video_count([p for p in inputs if not any(m['input_path']==p for m in identities)]),
            str(artifact),
            "[]",
            owner_user_id,
            _now(),
        ),
        )
    except Exception:
        if reserved:
            review_registry.release(job_id)
        raise
    with _job_lock:
        # 二次校验，避免竞态超发
        running = _running_ids_unlocked()
        if len(running) >= limit:
            execute(
                """
                UPDATE vr_jobs SET status='failed', error_summary=%s, finished_at=%s
                WHERE job_id=%s
                """,
                (f"并发已满（上限 {limit}）", _now(), job_id),
            )
            if reserved:
                review_registry.release(job_id)
            raise RuntimeError(
                f"已有 {len(running)} 个审核任务在运行（上限 {limit}）。请稍后再试"
            )
        _jobs[job_id] = {
            "proc": None,
            "thread": None,
            "logs": [],
            "cancel_event": threading.Event(),
            "project_id": payload.get("project_id") or payload.get("drama_project_id"),
            "deadline_monotonic": time.monotonic() + video_review_execution_timeout_sec(),
        }

    if _detached_worker_enabled():
        # The accepted job exists in MySQL before this independent child starts.
        # No Chrome extension connection is required after this point.
        try:
            worker = _spawn_review_sidecar(job_id, payload, artifact)
        except Exception as exc:
            execute(
                "UPDATE vr_jobs SET status='failed', error_summary=%s, finished_at=%s WHERE job_id=%s",
                ("独立审核进程启动失败，请查看后端日志", _now(), job_id),
            )
            if reserved:
                review_registry.release(job_id)
            with _job_lock:
                _jobs.pop(job_id, None)
            raise RuntimeError("独立审核进程启动失败") from exc
        with _job_lock:
            if job_id in _jobs:
                _jobs[job_id]["proc"] = worker
    else:
        # Compatibility fallback for older local RC2 installs.
        t = threading.Thread(target=_run_job_thread, args=(job_id, payload, artifact), daemon=True)
        with _job_lock:
            if job_id in _jobs:
                _jobs[job_id]["thread"] = t
        t.start()
    if submission_state is not None:
        submission_state["started"] = True
    return {
        "ok": True,
        "job_id": job_id,
        "status": "running",
        "video_count": len(identities) + collect_video_count([p for p in inputs if not any(m['input_path']==p for m in identities)]),
        "materials": identities,
        "review_version": payload["review_version"],
        "message": (
            f"已启动审核 · {len(inputs)} 个视频"
            + ("（直链抽帧）" if url_raw else "")
            + ("·已带登录头" if url_headers else "")
            + f"（任务槽 {len(running) + 1}/{limit}）"
        ),
        "artifact_dir": str(artifact),
        "ffmpeg_dir": ffdir,
        "running_count": len(running) + 1,
        "max_concurrent": limit,
        "ephemeral": True,
    }


def stop_job(job_id: str | None = None) -> dict[str, Any]:
    with _job_lock:
        targets = [job_id] if job_id else list(_running_ids_unlocked())
        stopped: list[str] = []
        for jid in targets:
            info = _jobs.get(jid) or {}
            event = info.get("cancel_event")
            if isinstance(event, threading.Event):
                event.set()
                stopped.append(jid)
    for jid in targets:
        # After an HTTP-server restart the sidecar may still be alive even
        # though the current HTTP process has no in-memory cancellation event.
        if not re.fullmatch(r"[0-9a-f]{16}", str(jid)):
            continue
        artifact = jobs_root() / str(jid)
        if _sidecar_alive(str(jid), artifact):
            (artifact / ".cancel-requested").touch()
            if jid not in stopped:
                stopped.append(jid)
    for jid in stopped:
        artifact = jobs_root() / str(jid)
        _append_log(str(jid), artifact, "⏹ 已请求停止检测。")
    return {"ok": True, "stopped": stopped, "job_id": job_id}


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
            "service=video-review-runner event=shutdown_requested runner_type=video_review "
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


def _norm_name_map_header(h: Any) -> str:
    text = str(h or "").replace("\ufeff", "").strip().lower()
    text = re.sub(r"[\s\u00a0]+", "_", text)
    return text.replace('"', "").replace("'", "").replace("“", "").replace("”", "")


def _find_name_map_header_row(table: list[list[Any]]) -> int:
    name_hints = ("name", "material_name", "filename", "file_name", "文件名", "素材名称", "素材名")
    url_hints = ("video_url", "file_url", "url", "media_url", "play_url", "视频地址", "预览地址")
    best_idx, best_score = 0, -1
    for i, row in enumerate(table[:8]):
        headers = [_norm_name_map_header(c) for c in row]
        score = 0
        for h in headers:
            if any(h == k or h.endswith(f"_{k}") or k in h for k in name_hints):
                score += 3
            if any(h == k or k in h for k in url_hints):
                score += 2
        if score > best_score:
            best_score = score
            best_idx = i
    return best_idx


def _find_name_col(headers: list[str]) -> int:
    exact = {"name", "material_name", "filename", "file_name", "文件名", "素材名称", "素材名"}
    for i, h in enumerate(headers):
        if h in exact:
            return i
    for i, h in enumerate(headers):
        if h == "name" or re.search(r"(^|_)(file_)?name$", h) or "文件名" in h or "素材名" in h:
            return i
    return -1


def _find_url_cols(headers: list[str]) -> list[int]:
    exact = ("video_url", "file_url", "url", "media_url", "play_url", "视频地址", "预览地址", "链接")
    out: list[int] = []
    for i, h in enumerate(headers):
        if h in exact or any(k in h for k in exact):
            out.append(i)
    return list(dict.fromkeys(out))


def _guess_name_col(table: list[list[Any]], header_idx: int) -> int:
    rows = table[header_idx + 1 : header_idx + 30]
    if not rows or not table[header_idx]:
        return -1
    col_count = len(table[header_idx])
    best, best_hits = -1, 0
    for c in range(col_count):
        hits = 0
        for row in rows:
            if c >= len(row):
                continue
            v = str(row[c] or "").strip()
            if re.search(r"\.(mp4|mov|mkv|webm|m4v|avi)\b", v, re.I) and not re.match(
                r"^https?://", v, re.I
            ):
                hits += 1
        if hits > best_hits:
            best_hits = hits
            best = c
    return best if best_hits >= 1 else -1


def _guess_url_cols(table: list[list[Any]], header_idx: int) -> list[int]:
    rows = table[header_idx + 1 : header_idx + 30]
    if not rows or not table[header_idx]:
        return []
    col_count = len(table[header_idx])
    idxs: list[int] = []
    for c in range(col_count):
        hits = 0
        for row in rows:
            if c >= len(row):
                continue
            v = str(row[c] or "").strip()
            if re.match(r"^https?://", v, re.I) and re.search(
                r"(\.mp4|video|oss|cdn|material)", v, re.I
            ):
                hits += 1
        if hits >= 1:
            idxs.append(c)
    return idxs


def _parse_name_map_table(table: list[list[Any]], *, source: str) -> dict[str, Any]:
    if len(table) < 2:
        raise RuntimeError("表格至少需要表头 + 一行数据")
    header_idx = _find_name_map_header_row(table)
    headers = [_norm_name_map_header(c) for c in (table[header_idx] or [])]
    name_idx = _find_name_col(headers)
    url_idxs = _find_url_cols(headers)
    if name_idx < 0:
        name_idx = _guess_name_col(table, header_idx)
    if not url_idxs:
        url_idxs = _guess_url_cols(table, header_idx)
    if name_idx < 0:
        preview = " | ".join(h for h in headers if h)[:200] or "(空)"
        raise RuntimeError(f"未找到名称列（需要 name / material_name / 文件名）。当前表头：{preview}")
    if not url_idxs:
        preview = " | ".join(h for h in headers if h)[:200] or "(空)"
        raise RuntimeError(f"未找到链接列（需要 video_url / file_url / url）。当前表头：{preview}")

    mappings: dict[str, str] = {}
    for row in table[header_idx + 1 :]:
        if name_idx >= len(row):
            continue
        name = str(row[name_idx] or "").strip()
        if not name or re.match(r"^https?://", name, re.I):
            continue
        for ui in url_idxs:
            if ui >= len(row):
                continue
            url = str(row[ui] or "").strip()
            if not re.match(r"^https?://", url, re.I):
                continue
            mappings[url] = name

    if not mappings:
        raise RuntimeError("表格中没有可用的 name↔链接 对应行")

    return {
        "ok": True,
        "source": source,
        "mapped": len(mappings),
        "mappings": mappings,
        "name_header": headers[name_idx] if 0 <= name_idx < len(headers) else "name",
        "url_headers": [headers[i] for i in url_idxs if 0 <= i < len(headers)],
    }


def _xlsx_to_table(data: bytes) -> list[list[Any]]:
    import io

    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("缺少 openpyxl，无法解析 Excel") from exc

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        if not wb.sheetnames:
            raise RuntimeError("Excel 为空工作簿")
        ws = wb[wb.sheetnames[0]]
        table: list[list[Any]] = []
        for row in ws.iter_rows(values_only=True):
            cells = [("" if c is None else c) for c in row]
            while cells and str(cells[-1]).strip() == "":
                cells.pop()
            if any(str(c).strip() for c in cells):
                table.append(cells)
        return table
    finally:
        wb.close()


def _csv_bytes_to_table(data: bytes) -> list[list[Any]]:
    import csv
    import io

    if data[:2] == b"\xff\xfe":
        text = data.decode("utf-16-le", errors="replace")
    elif data[:2] == b"\xfe\xff":
        text = data.decode("utf-16-be", errors="replace")
    else:
        text = data.decode("utf-8-sig", errors="replace")
        if text.count("\ufffd") > 3:
            for enc in ("gbk", "gb18030"):
                try:
                    text = data.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue

    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        delim = dialect.delimiter
    except csv.Error:
        delim = ","
        stripped = re.sub(r'"[^"]*"', '""', sample.splitlines()[0] if sample else "")
        counts = {",": stripped.count(","), ";": stripped.count(";"), "\t": stripped.count("\t")}
        best = max(counts, key=counts.get)
        if counts[best] > 0:
            delim = best

    reader = csv.reader(io.StringIO(text), delimiter=delim)
    return [row for row in reader if any(str(c).strip() for c in row)]


def parse_name_map_upload(*, filename: str, data: bytes) -> dict[str, Any]:
    """解析 CSV / XLSX 名称映射表，返回 url → name。"""
    if not data:
        raise RuntimeError("空文件")
    name = (filename or "map.csv").lower().strip()
    is_xlsx = name.endswith((".xlsx", ".xlsm")) or data[:2] == b"PK"
    if name.endswith(".xls") and not is_xlsx:
        raise RuntimeError("暂不支持旧版 .xls，请另存为 .xlsx 或 CSV UTF-8")
    if is_xlsx:
        table = _xlsx_to_table(data)
        return _parse_name_map_table(table, source="xlsx")
    table = _csv_bytes_to_table(data)
    return _parse_name_map_table(table, source="csv")


def _durable_batch_available() -> bool:
    from backend.plugins.tools_video_review import batch_queue
    return (batch_queue.enabled() and _detached_worker_enabled()) or batch_queue.remote_submission_enabled()


def meta(*, owner_user_id: int | None = None) -> dict[str, Any]:
    settings = get_vr_settings_public()
    running = list_running_job_ids()
    limit = max_concurrent_jobs()
    return {
        "ok": True,
        "feature": "video-review",
        "protocol_version": 2,
        "supports_durable_batch_queue": _durable_batch_available(),
        "supports_catalog_candidate_labels": True,
        "supported_viol_regions": ["general", "low", "high", "metap", "youtube_channel"],
        "page_material_preflight": True,
        "active_job_id": running[0] if running else None,
        "active_job_ids": running,
        "running_count": len(running),
        "max_concurrent": limit,
        "jobs": list_jobs(limit=20, owner_user_id=owner_user_id),
        **{k: v for k, v in settings.items() if k != "ok"},
    }
