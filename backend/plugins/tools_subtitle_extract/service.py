"""字幕提取服务：ASR（OpenAI Whisper 兼容）转写 + 字幕落盘。"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.db import ensure_schema, execute, fetchall, fetchone
from backend.integrations.direct_session import direct_session
from backend.services.module_settings import (
    env_first,
    module_data_dir,
    pick_secret,
    public_secret_fields,
    resolve_cred,
    write_json,
    write_text,
)

logger = logging.getLogger(__name__)

DEFAULT_API_BASE = "https://api.openai.com/v1"
DEFAULT_CLOUD_MODEL = "whisper-1"
DEFAULT_LOCAL_MODEL = "base"
DEFAULT_PROVIDER = "local"  # 免费本机 Whisper；cloud = OpenAI 兼容 API；mock = 压测
DEFAULT_LANGUAGE = "zh"
DEFAULT_FORMATS = "srt,vtt,json,txt"
LOCAL_MODELS = ("tiny", "base", "small", "medium", "large-v3")
# OpenAI Whisper /audio/transcriptions 官方支持的后缀（可直传，无需转码）
WHISPER_NATIVE_EXTS = {".flac", ".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".ogg", ".wav", ".webm"}
# 其它常见容器：用内置/系统 ffmpeg 转成 wav 再送 ASR
CONVERT_EXTS = {".mov", ".mkv", ".avi", ".m4v", ".wma", ".aac", ".mpg"}
MAX_UPLOAD_BYTES = 200 * 1024 * 1024  # 200MB

_local_models: dict[str, Any] = {}
_local_asr_ok: bool | None = None
_job_lock = threading.Lock()
_worker_pool: ThreadPoolExecutor | None = None
_worker_pool_size: int = 0


def max_concurrent_jobs() -> int:
    """同时执行 ASR 的上限；超出的任务在线程池队列中排队，避免无界线程把进程打崩。"""
    raw = (os.environ.get("SUBTITLE_EXTRACT_MAX_CONCURRENT") or "8").strip()
    try:
        n = int(raw)
    except ValueError:
        n = 8
    return max(1, min(n, 64))


def _get_worker_pool() -> ThreadPoolExecutor:
    global _worker_pool, _worker_pool_size
    size = max_concurrent_jobs()
    with _job_lock:
        if _worker_pool is None or _worker_pool_size != size:
            old = _worker_pool
            # 不立刻 shutdown(wait=True)，避免卡住在途任务；旧池随 GC/进程结束回收
            _worker_pool = ThreadPoolExecutor(
                max_workers=size,
                thread_name_prefix="subtitle-asr",
            )
            _worker_pool_size = size
            if old is not None:
                try:
                    old.shutdown(wait=False, cancel_futures=False)
                except TypeError:
                    old.shutdown(wait=False)
        return _worker_pool


def _resolve_ffmpeg() -> str | None:
    """优先系统 ffmpeg；没有则用 imageio-ffmpeg 自带二进制（无需用户手动安装）。"""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        path = imageio_ffmpeg.get_ffmpeg_exe()
        return path if path and Path(path).exists() else None
    except Exception:  # noqa: BLE001
        logger.debug("imageio-ffmpeg unavailable", exc_info=True)
        return None


def ffmpeg_available() -> bool:
    return bool(_resolve_ffmpeg())


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _normalize_provider(value: Any) -> str:
    text = str(value or DEFAULT_PROVIDER).strip().lower()
    if text in {"local", "offline", "faster-whisper", "whisper-local"}:
        return "local"
    if text in {"cloud", "openai", "api", "remote"}:
        return "cloud"
    if text in {"mock", "stub", "dry-run", "loadtest"}:
        return "mock"
    return DEFAULT_PROVIDER


def _default_model_for(provider: str) -> str:
    if provider == "local":
        return DEFAULT_LOCAL_MODEL
    if provider == "mock":
        return "mock"
    return DEFAULT_CLOUD_MODEL


def _ensure_provider_column() -> None:
    row = fetchone(
        """
        SELECT COUNT(*) AS c FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'se_settings' AND COLUMN_NAME = 'asr_provider'
        """
    ) or {}
    if int(row.get("c") or 0) == 0:
        try:
            execute(
                "ALTER TABLE se_settings ADD COLUMN asr_provider VARCHAR(32) NOT NULL "
                "DEFAULT 'local' COMMENT 'local|cloud' AFTER id"
            )
            # 存量配置：切到本机免费，避免继续打已欠费的 OpenAI
            execute(
                "UPDATE se_settings SET asr_provider='local', asr_model=%s, updated_at=%s WHERE id=1",
                (DEFAULT_LOCAL_MODEL, _now()),
            )
        except Exception:  # noqa: BLE001
            logger.debug("add asr_provider failed", exc_info=True)


def _ensure_tables() -> None:
    ensure_schema()
    execute(
        """
        CREATE TABLE IF NOT EXISTS se_settings (
          id TINYINT NOT NULL PRIMARY KEY,
          asr_provider VARCHAR(32) NOT NULL DEFAULT 'local',
          asr_api_base VARCHAR(512) NOT NULL DEFAULT 'https://api.openai.com/v1',
          asr_api_key VARCHAR(512) NOT NULL DEFAULT '',
          asr_model VARCHAR(128) NOT NULL DEFAULT 'base',
          default_language VARCHAR(16) NOT NULL DEFAULT 'zh',
          output_formats VARCHAR(64) NOT NULL DEFAULT 'srt,vtt,json,txt',
          updated_at DATETIME NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    _ensure_provider_column()
    execute(
        """
        CREATE TABLE IF NOT EXISTS se_jobs (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
          job_id VARCHAR(64) NOT NULL,
          source_name VARCHAR(512) NOT NULL DEFAULT '',
          status VARCHAR(32) NOT NULL DEFAULT 'pending',
          language VARCHAR(16) NULL,
          duration_sec DOUBLE NULL,
          segment_count INT NOT NULL DEFAULT 0,
          artifact_dir VARCHAR(1024) NOT NULL DEFAULT '',
          error_summary TEXT NULL,
          created_at DATETIME NULL,
          finished_at DATETIME NULL,
          UNIQUE KEY uk_se_jobs_job_id (job_id),
          KEY idx_se_jobs_created (created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    row = fetchone("SELECT id FROM se_settings WHERE id = 1")
    if not row:
        provider = _normalize_provider(env_first("SUBTITLE_ASR_PROVIDER") or DEFAULT_PROVIDER)
        execute(
            """
            INSERT INTO se_settings
              (id, asr_provider, asr_api_base, asr_api_key, asr_model, default_language, output_formats, updated_at)
            VALUES (1, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                provider,
                env_first("SUBTITLE_ASR_API_BASE", "OPENAI_BASE_URL") or DEFAULT_API_BASE,
                env_first("SUBTITLE_ASR_API_KEY", "OPENAI_API_KEY"),
                env_first("SUBTITLE_ASR_MODEL") or _default_model_for(provider),
                env_first("SUBTITLE_ASR_LANGUAGE") or DEFAULT_LANGUAGE,
                DEFAULT_FORMATS,
                _now(),
            ),
        )


def reap_stale_running_jobs() -> int:
    """启动时清理残留 running（进程被杀后不会再有人收尾）。"""
    _ensure_tables()
    try:
        rows = fetchall("SELECT job_id FROM se_jobs WHERE status='running'") or []
        msg = "转写中断（服务重启或进程退出），请重新上传"
        for r in rows:
            jid = str(r.get("job_id") or "").strip()
            if not jid:
                continue
            execute(
                """
                UPDATE se_jobs
                SET status='failed', error_summary=%s, finished_at=%s
                WHERE job_id=%s AND status='running'
                """,
                (msg, _now(), jid),
            )
        return len(rows)
    except Exception:  # noqa: BLE001
        logger.exception("reap_stale_running_jobs failed")
        return 0


def ensure_se_settings() -> dict[str, Any]:
    try:
        _ensure_tables()
        row = fetchone("SELECT * FROM se_settings WHERE id = 1") or {}
        provider = _normalize_provider(row.get("asr_provider") or DEFAULT_PROVIDER)
        model = str(row.get("asr_model") or _default_model_for(provider))
        # 切到本机免费模式时，把旧的 whisper-1 纠正为本地尺寸
        if provider == "local" and model == "whisper-1":
            model = DEFAULT_LOCAL_MODEL
            try:
                execute(
                    "UPDATE se_settings SET asr_provider=%s, asr_model=%s, updated_at=%s WHERE id=1",
                    (provider, model, _now()),
                )
            except Exception:  # noqa: BLE001
                pass
        elif provider == "local" and not str(row.get("asr_provider") or "").strip():
            try:
                execute(
                    "UPDATE se_settings SET asr_provider=%s, updated_at=%s WHERE id=1",
                    (provider, _now()),
                )
            except Exception:  # noqa: BLE001
                pass
        return {
            "asr_provider": provider,
            "asr_api_base": str(row.get("asr_api_base") or DEFAULT_API_BASE).rstrip("/"),
            "asr_api_key": str(row.get("asr_api_key") or ""),
            "asr_model": model,
            "default_language": str(row.get("default_language") or DEFAULT_LANGUAGE),
            "output_formats": str(row.get("output_formats") or DEFAULT_FORMATS),
            "updated_at": str(row.get("updated_at") or "") or None,
        }
    except Exception:  # noqa: BLE001
        logger.exception("se_settings unavailable, using defaults")
        provider = _normalize_provider(env_first("SUBTITLE_ASR_PROVIDER") or DEFAULT_PROVIDER)
        return {
            "asr_provider": provider,
            "asr_api_base": env_first("SUBTITLE_ASR_API_BASE", "OPENAI_BASE_URL") or DEFAULT_API_BASE,
            "asr_api_key": env_first("SUBTITLE_ASR_API_KEY", "OPENAI_API_KEY"),
            "asr_model": env_first("SUBTITLE_ASR_MODEL") or _default_model_for(provider),
            "default_language": env_first("SUBTITLE_ASR_LANGUAGE") or DEFAULT_LANGUAGE,
            "output_formats": DEFAULT_FORMATS,
            "updated_at": None,
        }


def local_asr_available() -> bool:
    global _local_asr_ok
    if _local_asr_ok is not None:
        return _local_asr_ok
    try:
        import faster_whisper  # noqa: F401

        _local_asr_ok = True
    except Exception:  # noqa: BLE001
        _local_asr_ok = False
    return bool(_local_asr_ok)


def get_se_settings_public() -> dict[str, Any]:
    row = ensure_se_settings()
    provider = row["asr_provider"]
    resolved_key = resolve_cred(row.get("asr_api_key"), "SUBTITLE_ASR_API_KEY", "OPENAI_API_KEY")
    secret = public_secret_fields(resolved_key)
    ready = provider in {"local", "mock"} or bool(resolved_key.strip())
    return {
        "ok": True,
        "asr_provider": provider,
        "asr_api_base": row["asr_api_base"],
        "asr_api_key_masked": secret["masked"],
        "has_asr_api_key": bool(resolved_key.strip()),
        "asr_ready": ready,
        "local_asr_available": local_asr_available(),
        "max_concurrent": max_concurrent_jobs(),
        "asr_model": row["asr_model"],
        "default_language": row["default_language"],
        "output_formats": row["output_formats"],
        "updated_at": row.get("updated_at"),
        "ffmpeg_available": ffmpeg_available(),
        "ffmpeg_source": (
            "system"
            if shutil.which("ffmpeg")
            else ("bundled" if ffmpeg_available() else "none")
        ),
        "local_models": list(LOCAL_MODELS),
    }


def update_se_settings(
    *,
    asr_provider: str | None = None,
    asr_api_base: str | None = None,
    asr_api_key: str | None = None,
    asr_model: str | None = None,
    default_language: str | None = None,
    output_formats: str | None = None,
) -> dict[str, Any]:
    _ensure_tables()
    cur = ensure_se_settings()
    provider = _normalize_provider(asr_provider if asr_provider is not None else cur["asr_provider"])
    base = (asr_api_base if asr_api_base is not None else cur["asr_api_base"]).strip().rstrip("/") or DEFAULT_API_BASE
    model = (asr_model if asr_model is not None else cur["asr_model"]).strip() or _default_model_for(provider)
    if provider == "local":
        if model not in LOCAL_MODELS:
            model = DEFAULT_LOCAL_MODEL
    elif provider == "mock":
        model = "mock"
    elif model in LOCAL_MODELS:
        model = DEFAULT_CLOUD_MODEL
    lang = (default_language if default_language is not None else cur["default_language"]).strip() or DEFAULT_LANGUAGE
    formats = (output_formats if output_formats is not None else cur["output_formats"]).strip() or DEFAULT_FORMATS
    key = pick_secret(asr_api_key, cur.get("asr_api_key"), "SUBTITLE_ASR_API_KEY", "OPENAI_API_KEY")
    execute(
        """
        UPDATE se_settings
        SET asr_provider=%s, asr_api_base=%s, asr_api_key=%s, asr_model=%s,
            default_language=%s, output_formats=%s, updated_at=%s
        WHERE id=1
        """,
        (provider, base, key, model, lang, formats, _now()),
    )
    return get_se_settings_public()


def _safe_name(name: str) -> str:
    text = re.sub(r"[^\w.\-一-龥]+", "_", (name or "upload").strip())
    return (text[:180] or "upload").strip("._") or "upload"


def _ts_srt(seconds: float) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000)))
    h, rem = divmod(ms_total, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ts_vtt(seconds: float) -> str:
    return _ts_srt(seconds).replace(",", ".")


def segments_to_srt(segments: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for i, seg in enumerate(segments, start=1):
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start = float(seg.get("start") or 0)
        end = float(seg.get("end") or start)
        if end < start:
            end = start
        lines.append(str(i))
        lines.append(f"{_ts_srt(start)} --> {_ts_srt(end)}")
        lines.append(text)
        lines.append("")
    return "\n".join(lines).strip() + ("\n" if lines else "")


def segments_to_vtt(segments: list[dict[str, Any]]) -> str:
    lines = ["WEBVTT", ""]
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start = float(seg.get("start") or 0)
        end = float(seg.get("end") or start)
        if end < start:
            end = start
        lines.append(f"{_ts_vtt(start)} --> {_ts_vtt(end)}")
        lines.append(text)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _normalize_segments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    segs = payload.get("segments")
    if isinstance(segs, list) and segs:
        out: list[dict[str, Any]] = []
        for item in segs:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            out.append(
                {
                    "id": item.get("id"),
                    "start": float(item.get("start") or 0),
                    "end": float(item.get("end") or item.get("start") or 0),
                    "text": text,
                }
            )
        return out
    text = str(payload.get("text") or "").strip()
    if not text:
        return []
    return [{"id": 0, "start": 0.0, "end": 0.0, "text": text}]


def _prepare_media_for_asr(src: Path, work_dir: Path, *, prefer_wav: bool = False) -> Path:
    """准备送给 ASR 的媒体：Whisper 原生格式可直传；本机模式或非常见格式则转 wav。"""
    ext = src.suffix.lower()
    if not ext:
        raise RuntimeError("文件缺少扩展名，请上传 mp3 / wav / m4a / mp4 等")
    if (not prefer_wav) and ext in WHISPER_NATIVE_EXTS:
        return src
    if ext == ".wav" and prefer_wav:
        return src
    if prefer_wav or ext in CONVERT_EXTS or ext in WHISPER_NATIVE_EXTS:
        ffmpeg = _resolve_ffmpeg()
        if not ffmpeg:
            if ext in WHISPER_NATIVE_EXTS:
                return src
            raise RuntimeError(
                "该格式需要转码，但未找到 ffmpeg。"
                "请安装依赖：pip install imageio-ffmpeg；或直接上传 mp3/wav/m4a/mp4/webm"
            )
        out = work_dir / "audio.wav"
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(src),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(out),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("ffmpeg 提取音频超时") from exc
        if proc.returncode != 0 or not out.exists():
            err = (proc.stderr or proc.stdout or "").strip()[-800:]
            raise RuntimeError(f"ffmpeg 提取音频失败：{err or 'unknown'}")
        return out
    raise RuntimeError(f"不支持的文件类型: {ext}，请上传音视频（mp3/wav/m4a/mp4/mov 等）")


def _get_local_model(model_name: str) -> Any:
    name = model_name if model_name in LOCAL_MODELS else DEFAULT_LOCAL_MODEL
    cached = _local_models.get(name)
    if cached is not None:
        return cached
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "本机 ASR 需要安装 faster-whisper：pip install faster-whisper"
        ) from exc
    logger.info("loading local whisper model=%s (first run may download)", name)
    model = WhisperModel(name, device="cpu", compute_type="int8")
    _local_models[name] = model
    return model


def _call_local_whisper(
    audio_path: Path,
    *,
    model: str,
    language: str | None,
) -> dict[str, Any]:
    whisper = _get_local_model(model)
    lang = (language or "").strip()
    lang_arg = None if (not lang or lang.lower() in {"auto", "detect"}) else lang
    segments_iter, info = whisper.transcribe(
        str(audio_path),
        language=lang_arg,
        vad_filter=True,
        beam_size=1,
    )
    segments: list[dict[str, Any]] = []
    for i, seg in enumerate(segments_iter):
        text = str(seg.text or "").strip()
        if not text:
            continue
        segments.append(
            {
                "id": i,
                "start": float(seg.start or 0),
                "end": float(seg.end or 0),
                "text": text,
            }
        )
    text = " ".join(s["text"] for s in segments).strip()
    duration = getattr(info, "duration", None)
    detected = getattr(info, "language", None) or lang_arg
    return {
        "text": text,
        "segments": segments,
        "language": detected,
        "duration": duration,
        "model": model if model in LOCAL_MODELS else DEFAULT_LOCAL_MODEL,
    }


def _call_mock_whisper(
    _audio_path: Path,
    *,
    language: str | None = None,
    filename: str = "",
) -> dict[str, Any]:
    """压测用：不调用真实 ASR，立刻生成可落盘的假字幕。"""
    label = Path(filename or "clip").stem or "clip"
    lang = (language or DEFAULT_LANGUAGE).strip() or "zh"
    segments = [
        {"id": 0, "start": 0.0, "end": 1.2, "text": f"[mock] {label} 开场"},
        {"id": 1, "start": 1.2, "end": 2.8, "text": f"[mock] {label} 对白"},
        {"id": 2, "start": 2.8, "end": 4.0, "text": f"[mock] {label} 结束"},
    ]
    return {
        "text": " ".join(s["text"] for s in segments),
        "segments": segments,
        "language": lang,
        "duration": 4.0,
        "model": "mock",
    }


def _call_cloud_whisper(
    audio_path: Path,
    *,
    api_base: str,
    api_key: str,
    model: str,
    language: str | None,
) -> dict[str, Any]:
    if not api_key.strip():
        raise RuntimeError("未配置 ASR API Key，请到模块配置填写，或改用「本机」模式")
    url = f"{api_base.rstrip('/')}/audio/transcriptions"
    data: dict[str, str] = {
        "model": model,
        "response_format": "verbose_json",
    }
    lang = (language or "").strip()
    if lang and lang.lower() not in {"auto", "detect", ""}:
        data["language"] = lang
    headers = {"Authorization": f"Bearer {api_key.strip()}"}
    with direct_session() as session:
        with audio_path.open("rb") as fh:
            files = {"file": (audio_path.name, fh, "application/octet-stream")}
            resp = session.post(url, headers=headers, data=data, files=files, timeout=600)
    if resp.status_code >= 400:
        detail = resp.text[:800]
        raise RuntimeError(f"ASR 请求失败 HTTP {resp.status_code}: {detail}")
    try:
        return resp.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"ASR 返回非 JSON：{resp.text[:400]}") from exc


def _job_dir(job_id: str) -> Path:
    day = datetime.now().strftime("%Y-%m-%d")
    root = module_data_dir("tools", "subtitle-extract") / day / job_id
    root.mkdir(parents=True, exist_ok=True)
    return root


def _insert_job(job_id: str, source_name: str, artifact_dir: str) -> None:
    execute(
        """
        INSERT INTO se_jobs
          (job_id, source_name, status, artifact_dir, created_at)
        VALUES (%s, %s, 'running', %s, %s)
        """,
        (job_id, source_name, artifact_dir, _now()),
    )


def _finish_job(
    job_id: str,
    *,
    status: str,
    language: str | None = None,
    duration_sec: float | None = None,
    segment_count: int = 0,
    error_summary: str | None = None,
) -> None:
    execute(
        """
        UPDATE se_jobs
        SET status=%s, language=%s, duration_sec=%s, segment_count=%s,
            error_summary=%s, finished_at=%s
        WHERE job_id=%s
        """,
        (status, language, duration_sec, segment_count, error_summary, _now(), job_id),
    )


def list_jobs(limit: int = 30) -> list[dict[str, Any]]:
    _ensure_tables()
    rows = fetchall(
        "SELECT * FROM se_jobs ORDER BY id DESC LIMIT %s",
        (max(1, min(100, int(limit))),),
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "job_id": r.get("job_id"),
                "source_name": r.get("source_name"),
                "status": r.get("status"),
                "language": r.get("language"),
                "duration_sec": r.get("duration_sec"),
                "segment_count": int(r.get("segment_count") or 0),
                "artifact_dir": r.get("artifact_dir"),
                "error_summary": r.get("error_summary"),
                "created_at": str(r.get("created_at") or "") or None,
                "finished_at": str(r.get("finished_at") or "") or None,
            }
        )
    return out


def get_job(job_id: str) -> dict[str, Any]:
    _ensure_tables()
    jid = (job_id or "").strip()
    row = fetchone("SELECT * FROM se_jobs WHERE job_id=%s", (jid,))
    if not row:
        raise RuntimeError(f"未知任务: {jid}")
    from backend.paths import PROJECT_ROOT

    raw_dir = str(row.get("artifact_dir") or "")
    artifact = Path(raw_dir)
    if not artifact.is_absolute():
        artifact = PROJECT_ROOT / "data" / raw_dir
    meta_path = artifact / "meta.json"
    result_path = artifact / "result.json"
    srt_path = artifact / "subtitle.srt"
    meta = {}
    result = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            meta = {}
    if result_path.exists():
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            result = {}
    srt_preview = ""
    if srt_path.exists():
        srt_preview = srt_path.read_text(encoding="utf-8")[:4000]
    try:
        rel = str(artifact.relative_to(PROJECT_ROOT / "data"))
    except Exception:  # noqa: BLE001
        rel = raw_dir
    return {
        "ok": True,
        "job_id": row.get("job_id"),
        "source_name": row.get("source_name"),
        "status": row.get("status"),
        "language": row.get("language"),
        "duration_sec": row.get("duration_sec"),
        "segment_count": int(row.get("segment_count") or 0),
        "artifact_dir": rel,
        "error_summary": row.get("error_summary"),
        "created_at": str(row.get("created_at") or "") or None,
        "finished_at": str(row.get("finished_at") or "") or None,
        "meta": meta,
        "text": result.get("text") or "",
        "segments": result.get("segments") or [],
        "srt_preview": srt_preview,
        "files": sorted([p.name for p in artifact.iterdir() if p.is_file()]) if artifact.exists() else [],
    }


def _process_transcribe_job(
    *,
    job_id: str,
    work: Path,
    src: Path,
    filename: str,
    provider: str,
    api_base: str,
    api_key: str,
    model: str,
    lang: str,
    formats: set[str],
    rel_dir: str,
) -> None:
    try:
        if provider == "mock":
            payload = _call_mock_whisper(src, language=lang, filename=filename)
            segments = list(payload.get("segments") or [])
        else:
            audio = _prepare_media_for_asr(src, work, prefer_wav=(provider == "local"))
            if provider == "local":
                payload = _call_local_whisper(audio, model=model, language=lang)
                segments = list(payload.get("segments") or [])
            else:
                payload = _call_cloud_whisper(
                    audio,
                    api_base=api_base,
                    api_key=api_key,
                    model=model,
                    language=lang,
                )
                segments = _normalize_segments(payload)
        text = str(payload.get("text") or "").strip()
        if not text and segments:
            text = " ".join(s["text"] for s in segments).strip()
        duration = payload.get("duration")
        try:
            duration_sec = float(duration) if duration is not None else None
        except Exception:  # noqa: BLE001
            duration_sec = None
        detected_lang = str(payload.get("language") or lang or "") or None

        write_json(
            work / "result.json",
            {
                "text": text,
                "language": detected_lang,
                "duration": duration_sec,
                "segments": segments,
                "model": model,
                "provider": provider,
            },
        )
        write_json(
            work / "meta.json",
            {
                "job_id": job_id,
                "source_name": filename,
                "provider": provider,
                "model": model,
                "api_base": api_base if provider == "cloud" else None,
                "language": detected_lang,
                "segment_count": len(segments),
                "duration_sec": duration_sec,
                "created_at": _now(),
                "formats": sorted(formats),
            },
        )
        if "txt" in formats or not formats:
            write_text(work / "subtitle.txt", text + ("\n" if text else ""))
        if "srt" in formats or not formats:
            write_text(work / "subtitle.srt", segments_to_srt(segments))
        if "vtt" in formats:
            write_text(work / "subtitle.vtt", segments_to_vtt(segments))
        if "json" in formats:
            write_json(work / "subtitle.json", {"text": text, "segments": segments})

        _finish_job(
            job_id,
            status="success",
            language=detected_lang,
            duration_sec=duration_sec,
            segment_count=len(segments),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("subtitle extract failed job=%s", job_id)
        _finish_job(job_id, status="failed", error_summary=str(exc)[:1000])
        write_json(
            work / "meta.json",
            {
                "job_id": job_id,
                "source_name": filename,
                "status": "failed",
                "error": str(exc),
                "created_at": _now(),
            },
        )


def transcribe_bytes(
    raw: bytes,
    *,
    filename: str,
    language: str | None = None,
) -> dict[str, Any]:
    """接收上传后立刻返回 job_id；ASR 在后台线程执行，避免卡住整个后端。"""
    if not raw:
        raise RuntimeError("空文件")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise RuntimeError(f"文件过大（>{MAX_UPLOAD_BYTES // (1024 * 1024)}MB）")

    _ensure_tables()
    settings = ensure_se_settings()
    provider = settings["asr_provider"]
    if provider == "local" and not local_asr_available():
        raise RuntimeError("本机 ASR 未安装，请执行：pip install faster-whisper")
    if provider == "cloud":
        api_key = resolve_cred(settings.get("asr_api_key"), "SUBTITLE_ASR_API_KEY", "OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("未配置 ASR API Key，请到模块配置填写，或改用本机模式")
    else:
        api_key = resolve_cred(settings.get("asr_api_key"), "SUBTITLE_ASR_API_KEY", "OPENAI_API_KEY")
    api_base = settings["asr_api_base"]
    model = settings["asr_model"]
    lang = (language if language is not None else settings["default_language"]).strip() or DEFAULT_LANGUAGE
    formats = {x.strip().lower() for x in (settings["output_formats"] or DEFAULT_FORMATS).split(",") if x.strip()}

    job_id = datetime.now().strftime("%H%M%S") + "-" + uuid.uuid4().hex[:8]
    work = _job_dir(job_id)
    safe = _safe_name(filename)
    src = work / f"source{Path(safe).suffix.lower() or '.bin'}"
    if not Path(safe).suffix and filename:
        orig_ext = Path(filename).suffix.lower()
        if orig_ext:
            src = work / f"source{orig_ext}"
    src.write_bytes(raw)
    from backend.paths import PROJECT_ROOT

    rel_dir = str(work.relative_to(PROJECT_ROOT / "data"))
    _insert_job(job_id, filename or safe, rel_dir)
    write_json(
        work / "meta.json",
        {
            "job_id": job_id,
            "source_name": filename,
            "status": "running",
            "provider": provider,
            "model": model,
            "created_at": _now(),
        },
    )

    pool = _get_worker_pool()
    pool.submit(
        _process_transcribe_job,
        job_id=job_id,
        work=work,
        src=src,
        filename=filename,
        provider=provider,
        api_base=api_base,
        api_key=api_key,
        model=model,
        lang=lang,
        formats=formats,
        rel_dir=rel_dir,
    )

    return {
        "ok": True,
        "job_id": job_id,
        "source_name": filename,
        "status": "running",
        "language": None,
        "duration_sec": None,
        "segment_count": 0,
        "text": "",
        "segments": [],
        "srt": "",
        "artifact_dir": rel_dir,
        "files": sorted(p.name for p in work.iterdir() if p.is_file()),
        "max_concurrent": max_concurrent_jobs(),
        "message": "已提交转写，请稍候（本机首次会下载模型）",
    }
