"""轻量后台任务调度（APScheduler）；插件注册 job，不改业务壳逻辑。"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_SCHEDULER = None
_STARTED = False


def get_scheduler():
    global _SCHEDULER
    if _SCHEDULER is None:
        from apscheduler.schedulers.background import BackgroundScheduler

        _SCHEDULER = BackgroundScheduler(timezone="Asia/Shanghai")
    return _SCHEDULER


def ensure_scheduler_started() -> None:
    global _STARTED
    with _LOCK:
        if _STARTED:
            return
        sched = get_scheduler()
        if not sched.running:
            sched.start(paused=False)
        _STARTED = True
        logger.info("platform job scheduler started")


def upsert_cron_job(
    job_id: str,
    func: Callable[..., Any],
    cron: str,
    *,
    kwargs: dict[str, Any] | None = None,
) -> None:
    """cron 形如 '0 8 * * *'（分 时 日 月 周）。"""
    ensure_scheduler_started()
    parts = (cron or "0 8 * * *").split()
    if len(parts) != 5:
        raise ValueError(f"无效 cron: {cron}")
    minute, hour, day, month, day_of_week = parts
    sched = get_scheduler()
    sched.add_job(
        func,
        trigger="cron",
        id=job_id,
        replace_existing=True,
        kwargs=kwargs or {},
        minute=minute,
        hour=hour,
        day=day,
        month=month,
        day_of_week=day_of_week,
        coalesce=True,
        max_instances=1,
    )
    logger.info("registered job %s cron=%s", job_id, cron)


def remove_job(job_id: str) -> None:
    sched = get_scheduler()
    try:
        sched.remove_job(job_id)
    except Exception:  # noqa: BLE001
        pass
