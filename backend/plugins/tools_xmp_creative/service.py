"""XMP 创意素材：按 Open API 文档拉取并落盘，筛选在本地做。

文档：
- 协议 https://help-xmp.mobvista.com/en/docs/4oMxJW
- 素材库 https://help-xmp.mobvista.com/docs/material_library_api
  POST /v2/media/material/list
  必填过滤（除 is_deleted/page/page_size 外至少一个）：
  start_date+end_date（创建时间，最长 30 天）或 folder_id 等
"""

from __future__ import annotations

import csv
import logging
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from backend.db import ensure_schema, execute as _base_execute, fetchall as _base_fetchall, fetchone as _base_fetchone
from backend.integrations.xmp_scraper.client import XmpApiError, XmpClient
from backend.services.module_settings import (
    module_data_dir,
    pick_secret,
    public_secret_fields,
    resolve_cred,
    write_json,
)

def _read_only(sql,params=(),many=False):
    from backend.db import db_conn
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql,tuple(params))
            return list(cur.fetchall() or []) if many else cur.fetchone()

def fetchone(sql,params=()):
    from .broker_policy import mode
    return _read_only(sql,params) if mode()=='broker' else _base_fetchone(sql,params)

def fetchall(sql,params=()):
    from .broker_policy import mode
    return _read_only(sql,params,True) if mode()=='broker' else _base_fetchall(sql,params)

def execute(sql,params=()):
    from .broker_policy import mode
    if mode()=='broker':
        from .sync_lease import execute as fenced
        return fenced(sql,params)
    return _base_execute(sql,params)

logger = logging.getLogger(__name__)

MODULE_CODE = "xmp-creative"
DEFAULT_BASE = "https://xmp-open.mobvista.com"
# 文档：单次日期跨度最长 30 天；按天切更稳
CHUNK_DAYS = 1
# Production keeps the conservative 50/page value until a real XMP API trial.
# For a controlled Broker pilot, 200/page reduces request count fourfold;
# it must be explicitly enabled and reconciled before being deployed to production.
PAGE_SIZE = int(os.getenv("XMP_MATERIAL_PAGE_SIZE", "50"))
if not 1 <= PAGE_SIZE <= 200:
    raise ValueError("XMP_MATERIAL_PAGE_SIZE must be 1..200")

# 专用线程池：爬取不占用 uvicorn 处理其它 API 的线程
_CRAWL_POOL: ThreadPoolExecutor | None = None
_CRAWL_POOL_LOCK = __import__("threading").Lock()


def _crawl_executor() -> ThreadPoolExecutor:
    global _CRAWL_POOL
    with _CRAWL_POOL_LOCK:
        if _CRAWL_POOL is None:
            _CRAWL_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="xmp-crawl")
        return _CRAWL_POOL


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _ensure_tables() -> None:
    from .broker_policy import mode
    if mode()=='broker':return  # Manual migrations only; no broker startup DDL.
    ensure_schema()
    execute(
        """
        CREATE TABLE IF NOT EXISTS xc_settings (
          id TINYINT NOT NULL PRIMARY KEY,
          client_id VARCHAR(128) NOT NULL DEFAULT '',
          client_secret VARCHAR(256) NOT NULL DEFAULT '',
          api_base VARCHAR(256) NOT NULL DEFAULT 'https://xmp-open.mobvista.com',
          folder_type INT NOT NULL DEFAULT 2,
          use_system_proxy TINYINT NOT NULL DEFAULT 0,
          updated_at DATETIME NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    try:
        execute(
            "ALTER TABLE xc_settings ADD COLUMN use_system_proxy TINYINT NOT NULL DEFAULT 0 AFTER folder_type"
        )
    except Exception:  # noqa: BLE001
        pass
    for col_sql in (
        "ALTER TABLE xc_settings ADD COLUMN schedule_enabled TINYINT NOT NULL DEFAULT 1 AFTER use_system_proxy",
        "ALTER TABLE xc_settings ADD COLUMN schedule_cron VARCHAR(64) NOT NULL DEFAULT '0 7 * * *' AFTER schedule_enabled",
        "ALTER TABLE xc_settings ADD COLUMN schedule_lookback_days INT NOT NULL DEFAULT 2 AFTER schedule_cron",
    ):
        try:
            execute(col_sql)
        except Exception:  # noqa: BLE001
            pass
    execute(
        """
        CREATE TABLE IF NOT EXISTS xc_jobs (
          job_id VARCHAR(36) NOT NULL PRIMARY KEY,
          status VARCHAR(32) NOT NULL DEFAULT 'pending',
          video_only TINYINT NOT NULL DEFAULT 1,
          folder_type INT NOT NULL DEFAULT 2,
          start_date VARCHAR(16) NULL,
          end_date VARCHAR(16) NULL,
          item_count INT NOT NULL DEFAULT 0,
          artifact_path VARCHAR(512) NULL,
          error_summary TEXT NULL,
          created_at DATETIME NULL,
          finished_at DATETIME NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    row = fetchone("SELECT id FROM xc_settings WHERE id = 1")
    if not row:
        execute(
            "INSERT INTO xc_settings (id, client_id, client_secret, api_base, folder_type, use_system_proxy, updated_at) "
            "VALUES (1, '', '', %s, 2, 0, %s)",
            (DEFAULT_BASE, _now()),
        )


def ensure_xc_settings() -> dict[str, Any]:
    try:
        _ensure_tables()
        row = fetchone("SELECT * FROM xc_settings WHERE id = 1") or {}
        from .broker_policy import mode
        if mode()=='broker' and not row:raise XmpApiError('公司XMP配置缺失；Broker不初始化默认配置')
        return {
            "client_id": str(row.get("client_id") or ""),
            "client_secret": str(row.get("client_secret") or ""),
            "api_base": str(row.get("api_base") or DEFAULT_BASE).rstrip("/") or DEFAULT_BASE,
            "folder_type": int(row.get("folder_type") or 2),
            "use_system_proxy": int(row.get("use_system_proxy") or 0) == 1,
            "schedule_enabled": int(row.get("schedule_enabled") if row.get("schedule_enabled") is not None else 1) == 1,
            "schedule_cron": str(row.get("schedule_cron") or "0 7 * * *").strip() or "0 7 * * *",
            "schedule_lookback_days": max(1, min(int(row.get("schedule_lookback_days") or 2), 30)),
            "updated_at": str(row.get("updated_at") or "") or None,
        }
    except Exception:  # noqa: BLE001
        from .broker_policy import mode
        if mode()=='broker':raise
        logger.exception("xc_settings unavailable")
        return {
            "client_id": "",
            "client_secret": "",
            "api_base": DEFAULT_BASE,
            "folder_type": 2,
            "use_system_proxy": False,
            "schedule_enabled": True,
            "schedule_cron": "0 7 * * *",
            "schedule_lookback_days": 2,
            "updated_at": None,
        }


def get_xc_settings_public() -> dict[str, Any]:
    row = ensure_xc_settings()
    secret = resolve_cred(row.get("client_secret"), "XMP_CLIENT_SECRET")
    client_id = (row.get("client_id") or "").strip() or resolve_cred(None, "XMP_CLIENT_ID")
    sec = public_secret_fields(secret)
    schedule = get_schedule_status()
    return {
        "ok": True,
        "client_id": client_id,
        "client_secret_masked": sec["masked"],
        "has_client_secret": bool(secret),
        "api_ready": bool(client_id and secret),
        "missing_config": [name for name, value in (("Client ID", client_id), ("Client Secret", secret)) if not value],
        "configuration_scope": "company",
        "api_base": _normalize_api_base(row["api_base"]),
        "folder_type": row["folder_type"],
        "use_system_proxy": bool(row.get("use_system_proxy")),
        "schedule_enabled": bool(row.get("schedule_enabled")),
        "schedule_cron": row.get("schedule_cron") or "0 7 * * *",
        "schedule_lookback_days": int(row.get("schedule_lookback_days") or 2),
        "schedule": schedule,
        "updated_at": row.get("updated_at"),
        "help_url": "https://help-xmp.mobvista.com/docs/material_library_api",
        "token_hint": (
            "同步只按文档调用 v2/media/material/list（创建日期），结果落盘后再本地筛选。"
            "默认定时：每天 07:00（Asia/Shanghai）自动拉取。"
        ),
    }


def get_schedule_status() -> dict[str, Any]:
    row = ensure_xc_settings()
    job_id = "xc_daily_crawl"
    next_run = None
    registered = False
    try:
        from backend.services.job_scheduler import get_scheduler

        job = get_scheduler().get_job(job_id)
        if job is not None:
            registered = True
            nrt = getattr(job, "next_run_time", None)
            if nrt is not None:
                next_run = nrt.isoformat()
    except Exception:  # noqa: BLE001
        logger.exception("read xmp schedule status failed")
    enabled = bool(row.get("schedule_enabled"))
    return {
        "job_id": job_id,
        "enabled": enabled,
        "cron": row.get("schedule_cron") or "0 7 * * *",
        "lookback_days": int(row.get("schedule_lookback_days") or 2),
        "registered": registered and enabled,
        "next_run_at": next_run if enabled else None,
        "timezone": "Asia/Shanghai",
    }


def run_scheduled_crawl() -> None:
    """定时任务入口：按 lookback 拉取并落盘。"""
    import os
    from .broker_policy import mode,require_owner
    if mode() not in ('broker', 'legacy'):return
    require_owner()
    row = ensure_xc_settings()
    if os.getenv("XMP_SYNC_SCHEDULE_ENABLED")!="1":
        logger.info("xmp scheduled crawl skipped (disabled)")
        return
    client_id = (row.get("client_id") or "").strip() or resolve_cred(None, "XMP_CLIENT_ID")
    secret = resolve_cred(row.get("client_secret"), "XMP_CLIENT_SECRET")
    if not client_id or not secret:
        logger.warning("xmp scheduled crawl skipped: missing credentials")
        return
    days = max(1, min(int(row.get("schedule_lookback_days") or 2), 30))
    end = date.today()
    start = end - timedelta(days=days - 1)
    logger.info("xmp scheduled crawl %s .. %s", start, end)
    if os.getenv("EVA_XMP_CENTRAL_QUEUE_WORKER") == "1":
        # One central durable queue handles BOTH the daily schedule and
        # colleagues' manual refreshes; jobs cannot collide at 07:00.
        from .central_queue import enqueue_scheduled
        queued = enqueue_scheduled({
            "start_date": start.isoformat(), "end_date": end.isoformat(),
            "folder_type": int(row.get("folder_type") or 2),
        })
        logger.info("xmp daily sync queued request=%s", queued["job_id"])
        return
    crawl_videos(
        start_date=start.isoformat(),
        end_date=end.isoformat(),
        folder_type=int(row.get("folder_type") or 2),
        background=True,
    )


def register_schedule_jobs() -> None:
    """Register the 07:00 sync and the owner-only central manual queue."""
    import os
    from .broker_policy import mode,require_owner
    if mode() not in ('broker', 'legacy'):return
    require_owner()
    from backend.services.job_scheduler import remove_job, upsert_cron_job

    _ensure_tables()
    # No new process or broker: piggyback on EVA's existing scheduler.
    # Disabled until the Mac mini queue migration is explicitly accepted.
    from .central_queue import register_owner_poller
    register_owner_poller()
    row = ensure_xc_settings()
    job_id = "xc_daily_crawl"
    if os.getenv("XMP_SYNC_SCHEDULE_ENABLED")!="1":
        remove_job(job_id)
        logger.info("xmp schedule job removed (disabled)")
        return
    cron = str(row.get("schedule_cron") or "0 7 * * *").strip() or "0 7 * * *"
    if len(cron.split()) != 5:
        cron = "0 7 * * *"
    upsert_cron_job(job_id, run_scheduled_crawl, cron)
    logger.info("xmp schedule registered cron=%s", cron)


def _normalize_api_base(raw: str | None) -> str:
    text = (raw or "").strip()
    if not text:
        return DEFAULT_BASE
    if not text.startswith(("http://", "https://")):
        text = "https://" + text
    lowered = text.lower()
    if "xmp-open." not in lowered and (
        "xmp.mobvista.com" in lowered or "xmp.nativex.com" in lowered or "xmp.ai" in lowered
    ):
        return DEFAULT_BASE
    parsed = urlparse(text)
    if parsed.username is not None or parsed.password is not None:
        return DEFAULT_BASE
    host = (parsed.netloc or "").lower()
    if not host:
        return DEFAULT_BASE
    if "xmp-open." in host:
        return f"{parsed.scheme or 'https'}://{parsed.netloc}".rstrip("/")
    if "xmp." in host and "open" not in host:
        return DEFAULT_BASE
    return f"{parsed.scheme or 'https'}://{parsed.netloc}".rstrip("/") or DEFAULT_BASE


def update_xc_settings(
    *,
    client_id: str | None = None,
    client_secret: str | None = None,
    api_base: str | None = None,
    folder_type: int | None = None,
    use_system_proxy: bool | None = None,
    schedule_enabled: bool | None = None,
    schedule_cron: str | None = None,
    schedule_lookback_days: int | None = None,
) -> dict[str, Any]:
    _ensure_tables()
    cur = ensure_xc_settings()
    new_id = (client_id if client_id is not None else cur["client_id"]).strip()
    new_secret = pick_secret(client_secret, cur.get("client_secret"), "XMP_CLIENT_SECRET")
    new_base = _normalize_api_base(api_base if api_base is not None else cur["api_base"])
    new_ft = int(folder_type if folder_type is not None else cur["folder_type"])
    if new_ft not in (1, 2):
        new_ft = 2
    new_proxy = int(bool(use_system_proxy if use_system_proxy is not None else cur.get("use_system_proxy")))
    new_sched = int(
        bool(schedule_enabled if schedule_enabled is not None else cur.get("schedule_enabled"))
    )
    new_cron = str(
        schedule_cron if schedule_cron is not None else cur.get("schedule_cron") or "0 7 * * *"
    ).strip() or "0 7 * * *"
    if len(new_cron.split()) != 5:
        raise XmpApiError("schedule_cron 应为 5 段，如 0 7 * * *（每天 07:00）")
    new_lb = int(
        schedule_lookback_days
        if schedule_lookback_days is not None
        else cur.get("schedule_lookback_days") or 2
    )
    new_lb = max(1, min(new_lb, 30))
    execute(
        "UPDATE xc_settings SET client_id=%s, client_secret=%s, api_base=%s, folder_type=%s, "
        "use_system_proxy=%s, schedule_enabled=%s, schedule_cron=%s, schedule_lookback_days=%s, updated_at=%s WHERE id=1",
        (new_id, new_secret, new_base, new_ft, new_proxy, new_sched, new_cron, new_lb, _now()),
    )
    try:
        register_schedule_jobs()
    except Exception:  # noqa: BLE001
        logger.exception("refresh xmp schedule failed")
    return get_xc_settings_public()


def _make_client(*, timeout: float = 45.0, min_interval_sec: float | None = None) -> XmpClient:
    import os

    from .broker_policy import require_owner
    require_owner()
    row = ensure_xc_settings()
    client_id = (row.get("client_id") or "").strip() or resolve_cred(None, "XMP_CLIENT_ID")
    secret = resolve_cred(row.get("client_secret"), "XMP_CLIENT_SECRET")
    base = _normalize_api_base(row.get("api_base"))
    # Normalize only this request; reads/syncs must not rewrite company settings.
    if row.get("use_system_proxy"):
        os.environ["EVA_USE_SYSTEM_PROXY"] = "1"
    else:
        os.environ.pop("EVA_USE_SYSTEM_PROXY", None)
    return XmpClient(
        client_id=client_id,
        client_secret=secret,
        base_url=base,
        timeout=timeout,
        min_interval_sec=min_interval_sec,
    )


def test_xmp_connection() -> dict[str, Any]:
    """连通性：tag/list + 今日 material/list 抽样。"""
    import time as _time

    row = ensure_xc_settings()
    base = _normalize_api_base(row.get("api_base"))
    parsed = urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise XmpApiError(
            "API Base 无效，请管理员配置 XMP Open API 或公司的代理根地址"
        )
    client = _make_client(timeout=20.0, min_interval_sec=0.2)
    t0 = _time.time()
    tags = client.list_tags(page=1, page_size=1)
    today = date.today().isoformat()
    materials = client.list_materials_page(
        page=1, page_size=5, is_deleted=0, start_date=today, end_date=today
    )
    elapsed = _time.time() - t0
    return {
        "ok": True,
        "elapsed_sec": round(elapsed, 2),
        "api_base": base,
        "tag_probe": len(tags),
        "material_probe": len(materials),
        "message": (
            f"连接成功（{base}）：鉴权通过，今日素材抽样 {len(materials)} 条。"
            "同步将按 start_date/end_date 调用 v2/media/material/list 并落盘。"
        ),
    }


def fail_stale_jobs(reason: str = "任务中断") -> None:
    _ensure_tables()
    execute(
        "UPDATE xc_jobs SET status=%s, error_summary=%s, finished_at=%s WHERE status='running'",
        ("error", reason[:1000], _now()),
    )


def _checkpoint_path(job_id: str) -> Path:
    from .broker_policy import data_root
    root=data_root()/"checkpoints";root.mkdir(parents=True,exist_ok=True)
    return root/f"{job_id}.json"


def _write_checkpoint(job_id,**kwargs):
    from .sync_lease import publish
    return publish(lambda:_write_checkpoint_unfenced(job_id,**kwargs))


def _write_checkpoint_unfenced(
    job_id: str,
    *,
    items: list[dict[str, Any]],
    start: date,
    end: date,
    folder_type: int,
    partial: bool = True,
) -> str:
    path = _checkpoint_path(job_id)
    kind_counts: dict[str, int] = {}
    for it in items:
        k = str(it.get("media_ref_kind") or "unknown")
        kind_counts[k] = kind_counts.get(k, 0) + 1
    payload = {
        "job_id": job_id,
        "fetched_at": _now(),
        "partial": partial,
        "mode": "api_material_list",
        "api": "POST /v2/media/material/list",
        "folder_type": folder_type,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "count": len(items),
        "media_ref_stats": kind_counts,
        "items": items,
    }
    write_json(path, payload)
    from backend.paths import PROJECT_ROOT

    try:
        rel = str(path.relative_to(PROJECT_ROOT))
    except Exception:  # noqa: BLE001
        rel = str(path)
    try:
        execute(
            "UPDATE xc_jobs SET item_count=%s, artifact_path=%s, error_summary=%s "
            "WHERE job_id=%s AND status='running'",
            (
                len(items),
                rel,
                f"{'断点保存' if partial else '进行中'}：已落盘 {len(items)} 条",
                job_id,
            ),
        )
    except Exception:  # noqa: BLE001
        logger.debug("checkpoint db update failed", exc_info=True)
    return rel


def recover_stale_jobs_on_startup() -> None:
    """Preserve checkpoints; a shared running row is not proof of a local dead worker.

    Historical clients recovered partial checkpoints as complete and interrupted
    other hosts' jobs on startup. Keep their artifacts readable, but leave state
    changes to an administrator who has checked the actual worker.
    """
    if os.getenv('EVA_UPDATER_ROOT'):
        return
    rows = fetchall("SELECT job_id FROM xc_jobs WHERE status='running'") or []
    if rows:
        logger.warning('XMP共享库有%s个running任务；启动不自动终止或标记成功，断点及旧索引保留',len(rows))


def _job_progress(job_id: str, message: str, *, hit: int = 0) -> None:
    try:
        execute(
            "UPDATE xc_jobs SET item_count=%s, error_summary=%s WHERE job_id=%s AND status='running'",
            (int(hit), str(message)[:1000], job_id),
        )
    except Exception:  # noqa: BLE001
        logger.debug("progress update failed", exc_info=True)


def _join_named_list(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value.strip()
    if not isinstance(value, list):
        return str(value)
    names: list[str] = []
    for item in value:
        if isinstance(item, dict):
            name = item.get("name") or item.get("user_name") or item.get("tag_name")
            if name is not None and str(name).strip():
                names.append(str(name).strip())
        elif item is not None and str(item).strip():
            names.append(str(item).strip())
    seen: set[str] = set()
    out: list[str] = []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return "、".join(out)


def classify_media_ref(file_url: str | None) -> dict[str, str]:
    """判断 file_url 是「远程视频链接」还是「本地视频文件路径」。

    文档字段 file_url = 文件地址。Open API 返回的通常是 CDN HTTPS 链接，
    不是已经下载到本机的视频文件。
    """
    raw = (file_url or "").strip()
    if not raw:
        return {
            "media_ref_kind": "empty",
            "media_ref_label": "无地址",
            "video_url": "",
        }
    lowered = raw.lower()
    if lowered.startswith(("http://", "https://")):
        return {
            "media_ref_kind": "remote_url",
            "media_ref_label": "视频链接地址",
            "video_url": raw,
        }
    if lowered.startswith("file://"):
        path = raw[7:]
        exists = Path(path).is_file()
        return {
            "media_ref_kind": "local_file" if exists else "local_path_missing",
            "media_ref_label": "本地视频文件" if exists else "本地路径（文件不存在）",
            "video_url": raw,
        }
    # 绝对/相对本地路径
    p = Path(raw)
    if p.is_file():
        return {
            "media_ref_kind": "local_file",
            "media_ref_label": "本地视频文件",
            "video_url": str(p.resolve()),
        }
    if raw.startswith("/") or (len(raw) > 2 and raw[1] == ":"):
        return {
            "media_ref_kind": "local_path_missing",
            "media_ref_label": "本地路径（文件不存在）",
            "video_url": raw,
        }
    return {
        "media_ref_kind": "unknown",
        "media_ref_label": "未知地址格式",
        "video_url": raw,
    }


def _normalize_item(item: dict[str, Any]) -> dict[str, Any]:
    file_url = str(item.get("file_url") or "").strip()
    media = classify_media_ref(file_url)
    folder_name = str(item.get("folder_name") or "")
    return {
        "id": item.get("material_id"),
        "local_id": item.get("user_material_id"),
        "name": item.get("material_name") or "",
        "video_url": media["video_url"],
        "file_url": file_url,
        "cover_url": item.get("url") or "",
        "media_ref_kind": media["media_ref_kind"],
        "media_ref_label": media["media_ref_label"],
        "material_type": item.get("material_type"),
        "format": item.get("format"),
        "duration": item.get("duration"),
        "size": item.get("size"),
        "folder_id": item.get("folder_id"),
        "folder_name": folder_name,
        "department": folder_name,
        "designer": _join_named_list(item.get("designer")),
        "customer": _join_named_list(item.get("customer")),
        "tags": _join_named_list(item.get("tag")),
        "md5": item.get("md5_file_id") or "",
        "created_time": item.get("created_time"),
        "updated_time": item.get("updated_time"),
        "is_deleted": item.get("is_deleted"),
        "audit_status": item.get("audit_status"),
    }


def _daterange_chunks(start: date, end: date, *, max_days: int = CHUNK_DAYS) -> list[tuple[date, date]]:
    if start > end:
        start, end = end, start
    # 文档最长 30 天
    span = max(1, min(int(max_days), 30))
    chunks: list[tuple[date, date]] = []
    cur = start
    while cur <= end:
        chunk_end = min(cur + timedelta(days=span - 1), end)
        chunks.append((cur, chunk_end))
        cur = chunk_end + timedelta(days=1)
    return chunks


def _folders_from_local_artifacts(*, query: str = "", limit: int = 200) -> list[dict[str, Any]]:
    """从已落盘的 materials/checkpoints 推断 folder_id ↔ 名称（不调 folder/list）。"""
    import json

    from .broker_policy import data_root
    root = data_root()
    q = (query or "").strip().lower()
    seen: dict[str, dict[str, Any]] = {}
    paths: list[Path] = []
    if root.is_dir():
        paths.extend(sorted(root.glob("*/materials_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:40])
        ck = root / "checkpoints"
        if ck.is_dir():
            paths.extend(sorted(ck.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:20])
    for path in paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for it in payload.get("items") or []:
            fid = it.get("folder_id")
            if fid is None or fid == "":
                continue
            name = str(it.get("folder_name") or "").strip()
            key = str(fid)
            if key in seen:
                continue
            if q and q not in name.lower() and q not in key:
                continue
            seen[key] = {
                "folder_id": int(fid) if str(fid).isdigit() else fid,
                "folder_name": name or f"folder_{fid}",
                "parent_folder_id": it.get("parent_folder_id"),
                "parent_folder_name": it.get("parent_folder_name") or "",
                "source": "local_cache",
            }
            if len(seen) >= limit:
                break
        if len(seen) >= limit:
            break
    rows = list(seen.values())
    rows.sort(key=lambda x: str(x.get("folder_name") or ""))
    return rows


def search_folders(
    *,
    query: str = "",
    folder_type: int | None = None,
    parent_folder_id: int | None = None,
    include_api: bool = False,
) -> dict[str, Any]:
    """查找 folder_id。

    默认只用本地已同步素材反查（快、不卡）。企业库 folder/list 全量易超时，
    仅当 include_api=True 或指定 parent_folder_id 逐级浏览时才调 API。
    """
    settings = ensure_xc_settings()
    ft = int(folder_type if folder_type is not None else settings.get("folder_type") or 2)
    if ft not in (1, 2):
        ft = 2
    q = (query or "").strip()
    api_rows: list[dict[str, Any]] = []
    api_error: str | None = None

    # 本地优先
    local_rows = _folders_from_local_artifacts(query=q, limit=500)

    # 仅在需要时调 folder/list（指定父目录逐级看，或显式 include_api）
    should_call_api = bool(include_api or parent_folder_id is not None)
    if should_call_api:
        try:
            client = _make_client(timeout=10.0, min_interval_sec=0.3)
            raw = client.list_folders(
                folder_type=ft,
                parent_folder_id=parent_folder_id if parent_folder_id is not None else None,
            )
            for row in raw:
                fid = row.get("folder_id")
                name = str(row.get("folder_name") or "").strip()
                if fid is None:
                    continue
                if q and q.lower() not in name.lower() and q not in str(fid):
                    continue
                api_rows.append(
                    {
                        "folder_id": fid,
                        "folder_name": name,
                        "parent_folder_id": row.get("parent_folder_id"),
                        "parent_folder_name": row.get("parent_folder_name") or "",
                        "folder_type": row.get("folder_type", ft),
                        "source": "api_folder_list",
                    }
                )
        except Exception as exc:  # noqa: BLE001
            api_error = str(exc)[:400]
            logger.warning("xmp folder/list failed: %s", exc)

    merged: dict[str, dict[str, Any]] = {}
    for row in local_rows + api_rows:
        merged[str(row.get("folder_id"))] = row
    items = list(merged.values())
    items.sort(key=lambda x: (str(x.get("folder_name") or ""), str(x.get("folder_id") or "")))

    if items:
        hint = (
            "已列出可用 folder_id。选中后同步会传给 material/list。"
            "网页素材库一般不直接显示 id：可在浏览器 F12→Network，点开目标文件夹，"
            "在接口 JSON 里搜 folder_id；或先按日期同步，再用关键词反查叶子目录名（如 0912）。"
        )
    elif api_error:
        hint = (
            f"folder/list 不可用：{api_error}。"
            "请先按日期同步一批，再用叶子目录名（如 0912）搜索；"
            "或在 XMP 网页 F12→Network 点文件夹，从返回 JSON 复制 folder_id。"
        )
    else:
        hint = (
            "暂无匹配。网页上看不见 id 是正常的。"
            "做法①：先按日期同步→再用叶子文件夹名搜索（常是 0912 / 一组 等）。"
            "做法②：打开 XMP 素材库，F12→Network，点目标文件夹，在响应里搜 folder_id。"
        )
    return {
        "ok": True,
        "folder_type": ft,
        "query": q,
        "parent_folder_id": parent_folder_id,
        "include_api": should_call_api,
        "count": len(items),
        "items": items[:500],
        "api_error": api_error,
        "hint": hint,
        "local_count": len(local_rows),
        "api_count": len(api_rows),
    }


def _fetch_materials_by_create_date(
    client: XmpClient,
    *,
    start: date | None,
    end: date | None,
    job_id: str | None = None,
    folder_type: int = 2,
    folder_ids: list[int] | None = None,
    include_updates: bool = True,
    update_start: date | None = None,
) -> list[dict[str, Any]]:
    """POST /v2/media/material/list：可传日期、folder_id，或两者一起（API 侧过滤）。"""
    seen: set[Any] = set()
    out: list[dict[str, Any]] = []
    fids = [int(x) for x in (folder_ids or []) if str(x).strip() != ""]
    last_ckpt = 0
    ck_start = start or date.today()
    ck_end = end or ck_start

    def _ingest(rows: list[dict[str, Any]]) -> None:
        nonlocal last_ckpt
        for raw in rows:
            key = raw.get("user_material_id") or raw.get("material_id") or raw.get("md5_file_id")
            if key in seen:
                updated=_normalize_item(raw)
                for pos,previous in enumerate(out):
                    if (previous.get('local_id') or previous.get('id') or previous.get('md5'))==key and str(updated.get('updated_time') or '')>=str(previous.get('updated_time') or ''):out[pos]=updated
                continue
            seen.add(key)
            out.append(_normalize_item(raw))
        if job_id and out and len(out) - last_ckpt >= 200:
            _write_checkpoint(
                job_id,
                items=out,
                start=ck_start,
                end=ck_end,
                folder_type=folder_type,
                partial=True,
            )
            last_ckpt = len(out)

    def _paginate(*, start_date: str | None, end_date: str | None, label: str, updated: bool = False) -> None:
        page = 1
        page_signatures=set()
        while True:
            try:
                from .sync_lease import CURRENT
                if CURRENT.get() is not None:CURRENT.get().assert_valid()
                rows = client.read_retry(client.list_materials_page,retry_rate_limit=True,
                    page=page,
                    page_size=PAGE_SIZE,
                    is_deleted=0,
                    folder_id=fids or None,
                    **({'start_date_up':start_date,'end_date_up':end_date} if updated else {'start_date':start_date,'end_date':end_date}),
                )
            except XmpApiError as exc:
                logger.warning("material list failed %s p%s: %s", label, page, exc)
                if job_id:
                    _job_progress(job_id, f"失败 {label} 第 {page} 页，保留断点及旧索引：{exc}", hit=len(out))
                raise
            if not rows:
                break
            import hashlib,json
            signature=hashlib.sha256(json.dumps(rows,sort_keys=True,default=str).encode()).hexdigest()
            if signature in page_signatures:
                # Offset pages can occasionally repeat during vendor caching
                # or updates. Recheck the *same page* twice; never skip a page
                # or publish a silently truncated catalog.
                import time
                for duplicate_attempt in range(2):
                    logger.warning(
                        "xmp duplicate page transient probe mode=%s window=%s..%s page=%d retry=%d sha=%s",
                        'update' if updated else 'create', start_date,end_date,page,
                        duplicate_attempt+1,signature[:12],
                    )
                    time.sleep(2**duplicate_attempt)
                    retry_rows=client.read_retry(
                        client.list_materials_page,retry_rate_limit=True,
                        page=page,page_size=PAGE_SIZE,is_deleted=0,folder_id=fids or None,
                        **({'start_date_up':start_date,'end_date_up':end_date}
                           if updated else {'start_date':start_date,'end_date':end_date}),
                    )
                    if not retry_rows:
                        raise XmpApiError(
                            f'重复分页后第{page}页突然为空，拒绝把不完整索引标记为成功')
                    retry_signature=hashlib.sha256(
                        json.dumps(retry_rows,sort_keys=True,default=str).encode()).hexdigest()
                    if retry_signature not in page_signatures:
                        rows,signature=retry_rows,retry_signature
                        break
                else:
                    raise XmpApiError(
                        f'分页返回重复（{"更新" if updated else "创建"} {start_date} '
                        f'第{page}页，连续重试仍相同），保留旧索引和断点')
            page_signatures.add(signature)
            _ingest(rows)
            if job_id:
                _job_progress(
                    job_id,
                    f"拉取 API：{label} 第 {page} 页，已存 {len(out)} 条"
                    + (f"（folder_id={fids}）" if fids else ""),
                    hit=len(out),
                )
            if len(rows) < PAGE_SIZE:
                break
            page += 1
            if page > 500:
                raise XmpApiError('分页超过安全上限，不能标记完整成功')

    if start is not None and end is not None:
        chunks = _daterange_chunks(start, end, max_days=CHUNK_DAYS)
        total = len(chunks)
        for idx, (s, e) in enumerate(chunks, start=1):
            label = f"{s.isoformat()}~{e.isoformat()}（{idx}/{total}）"
            if job_id:
                _job_progress(
                    job_id,
                    f"拉取 API：{label}，已存 {len(out)} 条"
                    + (f"；folder_id={fids}" if fids else ""),
                    hit=len(out),
                )
            _paginate(start_date=s.isoformat(), end_date=e.isoformat(), label=label)
            if job_id and out:
                _write_checkpoint(
                    job_id,
                    items=out,
                    start=start,
                    end=end,
                    folder_type=folder_type,
                    partial=True,
                )
                last_ckpt = len(out)
    elif fids:
        # 仅 folder_id：不按日切，直接分页
        if job_id:
            _job_progress(job_id, f"按 folder_id={fids} 拉取（无日期过滤）", hit=0)
        _paginate(start_date=None, end_date=None, label=f"folder_id={fids}")
        if job_id and out:
            _write_checkpoint(
                job_id,
                items=out,
                start=ck_start,
                end=ck_end,
                folder_type=folder_type,
                partial=True,
            )
    else:
        raise XmpApiError("请提供日期范围，或至少选择一个 folder_id")
    if start is not None and end is not None and include_updates:
        for s,e in _daterange_chunks(update_start or start,end,max_days=CHUNK_DAYS):
            _paginate(start_date=s.isoformat(),end_date=e.isoformat(),label='更新 '+s.isoformat(),updated=True)
    return out


def crawl_videos(
    *,
    video_only: bool = False,  # 保留参数兼容；拉取时不过滤，本地再筛
    folder_type: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    lookback_days: int = 7,
    folder_name_contains: str | None = None,  # 兼容旧前端；拉取阶段忽略
    folder_ids: list[int] | None = None,
    background: bool = True,
    job_id: str | None = None,
) -> dict[str, Any]:
    """按文档拉取素材元数据并落盘。可传 folder_id 在 API 侧缩小范围。

    默认后台线程执行：HTTP 立刻返回，不占用请求线程，其它功能可继续用。
    """
    from .broker_policy import require_owner
    require_owner()
    del video_only, folder_name_contains
    _ensure_tables()
    # Queued/running jobs may belong to another caller; a new crawl must not cancel them.

    settings = ensure_xc_settings()
    ft = int(folder_type if folder_type is not None else settings["folder_type"] or 2)
    if ft not in (1, 2):
        ft = 2

    fids = [int(x) for x in (folder_ids or []) if str(x).strip() != ""]
    use_dates = bool(start_date and end_date)
    if use_dates:
        s = date.fromisoformat(start_date[:10])
        e = date.fromisoformat(end_date[:10])
    elif fids:
        # 仅目录：不强制日期
        s = e = date.today()
        start_date = None
        end_date = None
    else:
        e = date.today()
        s = e - timedelta(days=max(1, min(int(lookback_days), 365)))
        start_date = s.isoformat()
        end_date = e.isoformat()
        use_dates = True

    if use_dates:
        if s > e:
            raise XmpApiError("开始日期不能晚于结束日期")
        if (e - s).days > 365:
            raise XmpApiError("单次同步跨度请不超过 365 天（接口按天切分请求）")

    scope = []
    if use_dates:
        scope.append(f"{start_date}~{end_date}")
    if fids:
        scope.append(f"folder_id={fids}")
    queue_msg = f"后台排队：拉取 {' + '.join(scope)}…"
    if job_id is not None:
        # Deterministic link to the accepted central request. If the process
        # crashes after INSERT, restarting can reconcile instead of recrawling.
        job_id = str(uuid.UUID(job_id))
    else:
        job_id = str(uuid.uuid4())
    from .sync_lease import controller
    from .broker_policy import node,host
    lease=controller().acquire(node(),host())
    try:
        lease.execute(
            "INSERT INTO xc_jobs (job_id, status, video_only, folder_type, start_date, end_date, created_at, error_summary) "
            "VALUES (%s, 'running', %s, %s, %s, %s, %s, %s)",
            (job_id, 0, ft, start_date, end_date, _now(), queue_msg),
        )
    except BaseException:
        lease.close();raise

    def _run_unscoped() -> None:
        try:
            logger.info(
                "xmp crawl start job=%s dates=%s..%s folder_ids=%s",
                job_id,
                start_date,
                end_date,
                fids,
            )
            _crawl_job_body(
                job_id=job_id,
                start=s if use_dates else None,
                end=e if use_dates else None,
                folder_type=ft,
                folder_ids=fids or None,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("xmp crawl failed")
            try:
                execute(
                    "UPDATE xc_jobs SET status=%s, error_summary=%s, finished_at=%s WHERE job_id=%s",
                    ("error", str(exc)[:1000], _now(), job_id),
                )
            except Exception:  # noqa: BLE001
                logger.exception("failed to mark xmp job error")

    def _run():
        with lease.scope():
            try:_run_unscoped()
            finally:lease.close()

    if background:
        # 独立线程池，避免占满 uvicorn 默认线程池导致其它接口卡住
        try:_crawl_executor().submit(_run)
        except BaseException:lease.close();raise
        return {
            "ok": True,
            "job_id": job_id,
            "status": "running",
            "count": 0,
            "mode": "api_material_list",
            "folder_ids": fids,
            "async": True,
            "message": (
                f"已提交后台任务 {job_id[:8]}（{' + '.join(scope)}）。"
                "可继续使用其它功能；本页任务列表会自动刷新。"
            ),
            "items": [],
        }

    _run()
    return get_job(job_id)


def _crawl_job_body(**kwargs):
    import fcntl
    from .broker_policy import data_root
    from .sync_lease import active
    active().assert_valid()
    root=data_root();root.mkdir(parents=True,exist_ok=True)
    with (root/'sync.lock').open('a+') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('本机XMP同步正在执行；本次不重复同步，也不终止已有任务')
        return _crawl_job_body_locked(**kwargs)


def _crawl_job_body_locked(
    *,
    job_id: str,
    start: date | None,
    end: date | None,
    folder_type: int,
    folder_ids: list[int] | None = None,
) -> dict[str, Any]:
    from .sync_lease import active
    active().assert_valid()
    # XMP material/list takes 16-30s per page under current vendor load;
    # 25s caused false read timeouts. This affects bulk sync only.
    client = _make_client(timeout=45.0, min_interval_sec=1.6)
    from .materials import Index,client_scope
    from .broker_policy import data_root
    index=Index(data_root());scope_id=client_scope(client)
    watermark=index.path.parent/('last-complete-'+scope_id+'.json');update_start=start
    previous=active().watermark(scope_id)
    if start and end and previous:
        previous=previous-timedelta(days=1)
        if (end-previous).days>365:raise XmpApiError('同步水位中断超过365天，请管理员分段补抓更新')
        update_start=min(start,previous)
    fids = folder_ids or []
    scope = []
    if start and end:
        scope.append(f"{start.isoformat()}~{end.isoformat()}")
    if fids:
        scope.append(f"folder_id={fids}")
    _job_progress(job_id, f"开始调用 v2/media/material/list：{' + '.join(scope) or '…'}", hit=0)
    items = _fetch_materials_by_create_date(
        client,
        start=start,
        end=end,
        job_id=job_id,
        folder_type=folder_type,
        folder_ids=fids or None,
        update_start=update_start,
    )
    items.sort(key=lambda x: str(x.get("created_time") or ""), reverse=True)

    # 统计链接类型
    kind_counts: dict[str, int] = {}
    for it in items:
        k = str(it.get("media_ref_kind") or "unknown")
        kind_counts[k] = kind_counts.get(k, 0) + 1

    out_dir=index.path.parent/datetime.now().strftime("%Y-%m-%d");out_dir.mkdir(parents=True,exist_ok=True)
    stamp = datetime.now().strftime("%H%M%S")
    json_path = out_dir / f"materials_{stamp}_{job_id[:8]}.json"
    csv_path = out_dir / f"materials_{stamp}_{job_id[:8]}.csv"

    payload = {
        "job_id": job_id,
        "credential_scope": scope_id,
        "complete": False,
        "fetched_at": _now(),
        "mode": "api_material_list",
        "api": "POST /v2/media/material/list",
        "doc": "https://help-xmp.mobvista.com/docs/material_library_api",
        "folder_type": folder_type,
        "folder_ids": fids,
        "start_date": start.isoformat() if start else None,
        "end_date": end.isoformat() if end else None,
        "count": len(items),
        "media_ref_stats": kind_counts,
        "note": (
            "file_url 已分类：remote_url=视频链接地址；local_file=本地视频文件。"
            "本同步只落盘元数据与链接，不下载视频二进制。"
            + (" 已按 folder_id 在 API 侧过滤。" if fids else "")
        ),
        "items": items,
    }
    import tempfile,os
    stage=Path(tempfile.mkdtemp(prefix=".pending-",dir=out_dir))
    staged_json=stage/json_path.name;staged_csv=stage/csv_path.name
    write_json(staged_json, payload)

    fieldnames = [
        "id",
        "local_id",
        "name",
        "media_ref_kind",
        "media_ref_label",
        "video_url",
        "file_url",
        "designer",
        "folder_name",
        "folder_id",
        "tags",
        "customer",
        "cover_url",
        "material_type",
        "duration",
        "size",
        "format",
        "md5",
        "created_time",
        "updated_time",
    ]
    with staged_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in items:
            writer.writerow({k: row.get(k, "") for k in fieldnames})

    from backend.paths import PROJECT_ROOT

    try:
        artifact_rel = str(json_path.relative_to(PROJECT_ROOT))
        csv_rel = str(csv_path.relative_to(PROJECT_ROOT))
    except Exception:  # noqa: BLE001
        artifact_rel = str(json_path)
        csv_rel = str(csv_path)

    def commit_files():
        payload['complete']=True
        write_json(staged_json,payload)
        os.replace(staged_csv,csv_path);os.replace(staged_json,json_path)
        index.put(scope_id,items)
        import hashlib
        from .broker_policy import node,host
        write_json(json_path.with_suffix(json_path.suffix+'.receipt.json'),{
            'source_node_id':node(),'source_host':host(),'credential_scope':scope_id,
            'fencing_token':active().token,'json_sha256':hashlib.sha256(json_path.read_bytes()).hexdigest(),
            'csv_sha256':hashlib.sha256(csv_path.read_bytes()).hexdigest()})
    from .sync_lease import publish
    try:
        stats_txt="，".join(f"{k}={v}" for k,v in sorted(kind_counts.items())) or "无"
        # Publish the company catalog and mark the job DONE in the SAME
        # MySQL transaction. Previously a job could be done while
        # xc_material_catalog was still days old.
        from .broker_policy import mode
        kwargs = {}
        if mode() == 'legacy':
            from .central_catalog_writer import publish_in_transaction
            kwargs['db_prepare'] = lambda cur: publish_in_transaction(
                cur, items, folder_type=folder_type)
        active().complete(
            "UPDATE xc_jobs SET status=%s,item_count=%s,artifact_path=%s,error_summary=%s,finished_at=%s WHERE job_id=%s AND status='running'",
            ('done',len(items),artifact_rel,f'完成 {len(items)} 条；地址类型：{stats_txt}',_now(),job_id),
            scope_id,end if end and end>=date.today() and not fids else None,
            prepare=commit_files,**kwargs)
        if end and end>=date.today() and not fids:
            def project_watermark():
                with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=watermark.parent,delete=False) as stream:
                    import json
                    json.dump({'updated_through':end.isoformat(),'source':'database_lease_control'},stream)
                    stream.flush();os.fsync(stream.fileno());pending=stream.name
                os.replace(pending,watermark)
            publish(project_watermark)
    finally:
        import shutil
        shutil.rmtree(stage,ignore_errors=True)
    return {
        "ok": True,
        "job_id": job_id,
        "count": len(items),
        "mode": "api_material_list",
        "media_ref_stats": kind_counts,
        "items": items,
        "artifact_json": artifact_rel,
        "artifact_csv": csv_rel,
    }


def list_jobs(limit: int = 30) -> list[dict[str, Any]]:
    _ensure_tables()
    rows = fetchall(
        "SELECT job_id, status, video_only, folder_type, start_date, end_date, item_count, "
        "artifact_path, error_summary, created_at, finished_at "
        "FROM xc_jobs ORDER BY created_at DESC LIMIT %s",
        (max(1, min(int(limit), 100)),),
    )
    return [dict(r) for r in (rows or [])]


def get_job(job_id: str) -> dict[str, Any]:
    _ensure_tables()
    row = fetchone("SELECT * FROM xc_jobs WHERE job_id=%s", (job_id,))
    if not row:
        raise LookupError(f"任务不存在: {job_id}")
    data = dict(row)
    items: list[dict[str, Any]] = []
    path = data.get("artifact_path")
    if path:
        try:
            from backend.paths import PROJECT_ROOT
            import json

            p = PROJECT_ROOT / path
            if p.is_file():
                payload = json.loads(p.read_text(encoding="utf-8"))
                items = list(payload.get("items") or [])
        except Exception:  # noqa: BLE001
            logger.exception("load artifact failed")
    return {"ok": True, **data, "items": items}
