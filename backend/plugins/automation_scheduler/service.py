"""平台定时任务：查看系统 job + 管理自定义流水线 Cron。"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Callable

from backend.db import ensure_schema, execute, fetchall, fetchone
from backend.services.job_scheduler import get_scheduler, remove_job, upsert_cron_job
from backend.services.module_settings import module_data_dir, write_json

logger = logging.getLogger(__name__)

PIPELINE_KINDS = {
    "heartbeat": "心跳（仅留痕）",
    "data_analysis.sync": "数据分析同步",
    "auto_push.run": "自动推送（按规则）",
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _as_dict_json(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _ensure_tables() -> None:
    ensure_schema()
    execute(
        """
        CREATE TABLE IF NOT EXISTS sch_settings (
          id TINYINT NOT NULL PRIMARY KEY,
          timezone VARCHAR(64) NOT NULL DEFAULT 'Asia/Shanghai',
          updated_at DATETIME NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    execute(
        """
        CREATE TABLE IF NOT EXISTS sch_jobs (
          id BIGINT AUTO_INCREMENT PRIMARY KEY,
          code VARCHAR(64) NOT NULL,
          name VARCHAR(128) NOT NULL,
          pipeline_kind VARCHAR(64) NOT NULL,
          cron_expr VARCHAR(64) NOT NULL DEFAULT '0 8 * * *',
          enabled TINYINT NOT NULL DEFAULT 1,
          args_json JSON NULL,
          last_run_at DATETIME NULL,
          last_status VARCHAR(32) NULL,
          last_summary VARCHAR(512) NULL,
          updated_at DATETIME NULL,
          UNIQUE KEY uk_sch_jobs_code (code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    if not fetchone("SELECT id FROM sch_settings WHERE id = 1"):
        execute(
            "INSERT INTO sch_settings (id, timezone, updated_at) VALUES (1, 'Asia/Shanghai', %s)",
            (_now(),),
        )


def ensure_sch_settings() -> dict[str, Any]:
    try:
        _ensure_tables()
        row = fetchone("SELECT * FROM sch_settings WHERE id = 1") or {}
        return {
            "timezone": str(row.get("timezone") or "Asia/Shanghai"),
            "updated_at": str(row.get("updated_at") or "") or None,
        }
    except Exception:  # noqa: BLE001
        logger.exception("sch_settings unavailable")
        return {"timezone": "Asia/Shanghai", "updated_at": None}


def get_sch_settings_public() -> dict[str, Any]:
    return {"ok": True, **ensure_sch_settings()}


def update_sch_settings(*, timezone: str | None = None) -> dict[str, Any]:
    _ensure_tables()
    tz = (timezone or "Asia/Shanghai").strip() or "Asia/Shanghai"
    execute(
        "UPDATE sch_settings SET timezone=%s, updated_at=%s WHERE id=1",
        (tz, _now()),
    )
    return ensure_sch_settings()


def list_platform_jobs() -> list[dict[str, Any]]:
    ensure_sch_settings()
    out: list[dict[str, Any]] = []
    try:
        sched = get_scheduler()
        for job in sched.get_jobs():
            nrt = getattr(job, "next_run_time", None)
            trigger = str(job.trigger) if job.trigger is not None else ""
            out.append(
                {
                    "job_id": job.id,
                    "name": job.name or job.id,
                    "next_run_at": nrt.isoformat() if nrt is not None else None,
                    "trigger": trigger,
                    "pending": bool(getattr(job, "pending", False)),
                }
            )
    except Exception:  # noqa: BLE001
        logger.exception("list platform jobs failed")
    out.sort(key=lambda x: x.get("job_id") or "")
    return out


def list_jobs() -> list[dict[str, Any]]:
    _ensure_tables()
    rows = fetchall("SELECT * FROM sch_jobs ORDER BY id")
    for r in rows:
        r["args"] = _as_dict_json(r.get("args_json"))
        r["enabled"] = bool(r.get("enabled", 1))
        r["last_run_at"] = str(r.get("last_run_at") or "") or None
        r["updated_at"] = str(r.get("updated_at") or "") or None
    return rows


def get_job(code: str) -> dict[str, Any]:
    _ensure_tables()
    row = fetchone("SELECT * FROM sch_jobs WHERE code = %s", (code,))
    if not row:
        raise RuntimeError(f"未知任务: {code}")
    row["args"] = _as_dict_json(row.get("args_json"))
    row["enabled"] = bool(row.get("enabled", 1))
    return row


def upsert_job(
    code: str,
    *,
    name: str | None = None,
    pipeline_kind: str | None = None,
    cron_expr: str | None = None,
    enabled: bool | None = None,
    args: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _ensure_tables()
    code = (code or "").strip()
    if not code:
        raise RuntimeError("code 不能为空")
    existing = fetchone("SELECT * FROM sch_jobs WHERE code = %s", (code,))
    kind = pipeline_kind or (existing or {}).get("pipeline_kind") or "heartbeat"
    if kind not in PIPELINE_KINDS:
        raise RuntimeError(f"不支持的流水线: {kind}")
    cron = (cron_expr if cron_expr is not None else (existing or {}).get("cron_expr") or "0 8 * * *").strip()
    if len(cron.split()) != 5:
        raise RuntimeError("cron 应为 5 段表达式，如 0 8 * * *")
    display = (name if name is not None else (existing or {}).get("name") or code).strip() or code
    en = enabled if enabled is not None else bool((existing or {}).get("enabled", 1))
    args_obj = args if args is not None else _as_dict_json((existing or {}).get("args_json"))
    args_json = json.dumps(args_obj, ensure_ascii=False)
    now = _now()
    if existing:
        execute(
            """
            UPDATE sch_jobs
            SET name=%s, pipeline_kind=%s, cron_expr=%s, enabled=%s, args_json=%s, updated_at=%s
            WHERE code=%s
            """,
            (display[:128], kind, cron, 1 if en else 0, args_json, now, code),
        )
    else:
        execute(
            """
            INSERT INTO sch_jobs (code, name, pipeline_kind, cron_expr, enabled, args_json, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (code[:64], display[:128], kind, cron, 1 if en else 0, args_json, now),
        )
    register_user_jobs()
    return get_job(code)


def delete_job(code: str) -> None:
    _ensure_tables()
    remove_job(f"sch_user_{code}")
    execute("DELETE FROM sch_jobs WHERE code = %s", (code,))


def _run_pipeline(kind: str, args: dict[str, Any]) -> dict[str, Any]:
    if kind == "heartbeat":
        return {"ok": True, "summary": "heartbeat ok", "status": "success"}
    if kind == "data_analysis.sync":
        from backend.plugins.tools_data_analysis.service import DEFAULT_SOURCE_CODE, sync_source

        code = str(args.get("source_code") or DEFAULT_SOURCE_CODE)
        return sync_source(code, force=bool(args.get("force") or False))
    if kind == "auto_push.run":
        from backend.plugins.automation_auto_push.service import DEFAULT_RULE_CODE, run_push

        rule = str(args.get("rule_code") or DEFAULT_RULE_CODE)
        return run_push(rule, dry_run=False, from_schedule=True)
    raise RuntimeError(f"未知流水线: {kind}")


def _persist_run(job: dict[str, Any], result: dict[str, Any]) -> None:
    try:
        day = datetime.now().strftime("%Y-%m-%d")
        stamp = datetime.now().strftime("%H%M%S")
        folder = module_data_dir("automation", "scheduler", day, f"{job.get('code')}_{stamp}")
        write_json(
            folder / "result.json",
            {
                "job": {
                    "code": job.get("code"),
                    "name": job.get("name"),
                    "pipeline_kind": job.get("pipeline_kind"),
                    "cron_expr": job.get("cron_expr"),
                },
                "result": result,
                "finished_at": _now(),
            },
        )
    except Exception:  # noqa: BLE001
        logger.exception("persist scheduler run failed")


def run_job_now(code: str) -> dict[str, Any]:
    job = get_job(code)
    try:
        result = _run_pipeline(str(job.get("pipeline_kind")), job.get("args") or {})
        status = "success" if result.get("ok", True) else "failed"
        summary = str(result.get("summary") or status)[:512]
        execute(
            "UPDATE sch_jobs SET last_run_at=%s, last_status=%s, last_summary=%s, updated_at=%s WHERE code=%s",
            (_now(), status, summary, _now(), code),
        )
        _persist_run(job, result)
        return {"ok": bool(result.get("ok", True)), "status": status, "summary": summary, "result": result}
    except Exception as exc:  # noqa: BLE001
        logger.exception("scheduler job failed code=%s", code)
        execute(
            "UPDATE sch_jobs SET last_run_at=%s, last_status=%s, last_summary=%s, updated_at=%s WHERE code=%s",
            (_now(), "failed", str(exc)[:512], _now(), code),
        )
        return {"ok": False, "status": "failed", "summary": str(exc)}


def register_user_jobs() -> None:
    """按库内自定义任务同步 APScheduler。"""
    try:
        _ensure_tables()
    except Exception:  # noqa: BLE001
        logger.exception("ensure sch tables failed")
        return
    try:
        rows = fetchall("SELECT * FROM sch_jobs")
    except Exception:  # noqa: BLE001
        logger.exception("load sch_jobs failed")
        return

    for row in rows:
        code = str(row.get("code") or "")
        if not code:
            continue
        job_id = f"sch_user_{code}"
        if not row.get("enabled"):
            remove_job(job_id)
            continue
        cron = row.get("cron_expr") or "0 8 * * *"

        def _make(job_code: str) -> Callable[[], None]:
            def _job() -> None:
                try:
                    run_job_now(job_code)
                except Exception:  # noqa: BLE001
                    logger.exception("scheduled user job failed code=%s", job_code)

            return _job

        try:
            upsert_cron_job(job_id, _make(code), cron)
        except Exception:  # noqa: BLE001
            logger.exception("register user job failed code=%s", code)


def pipeline_options() -> list[dict[str, str]]:
    return [{"kind": k, "label": v} for k, v in PIPELINE_KINDS.items()]
