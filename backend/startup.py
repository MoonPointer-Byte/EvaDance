"""Non-blocking, independently reported EVA initialization steps."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable

from backend.runtime_health import (
    mark_initialization_finished,
    mark_initialization_started,
    mark_initialization_step,
)


log = logging.getLogger("uvicorn.error")
_run_lock = threading.Lock()


def _steps() -> list[tuple[str, Callable[[], object]]]:
    from backend.auth.service import ensure_auth_schema
    from backend.plugins.automation_auto_push import service as auto_push
    from backend.plugins.automation_native_allocation.routes import NA_TABLE
    from backend.plugins.automation_promo_highlight import service as promo
    from backend.plugins.automation_scheduler import service as scheduler
    from backend.plugins.tools_csv_viewer import service as csv_viewer
    from backend.plugins.tools_data_analysis import service as data_analysis
    from backend.plugins.tools_subtitle_extract import service as subtitle_extract
    from backend.plugins.tools_video_edit import service as video_edit
    from backend.plugins.tools_video_review import service as video_review
    from backend.plugins.tools_video_review import batch_queue
    from backend.plugins.tools_xmp_creative import service as xmp
    from backend.services.cred_settings_store import ensure_row, validate_satori_runtime_tables
    from backend.services.platform_store import migrate_yaml_once

    return [
        ("auth_schema", ensure_auth_schema),
        ("platform_migration", migrate_yaml_once),
        ("satori_runtime_config", validate_satori_runtime_tables),
        ("data_analysis_source", data_analysis.ensure_default_source),
        ("data_analysis_settings", data_analysis.ensure_da_settings),
        ("data_analysis_jobs", data_analysis.register_sync_jobs),
        ("auto_push_rule", auto_push.ensure_default_rule),
        ("auto_push_settings", auto_push.ensure_ap_settings),
        ("auto_push_jobs", auto_push.register_push_jobs),
        ("scheduler_settings", scheduler.ensure_sch_settings),
        ("scheduler_jobs", scheduler.register_user_jobs),
        ("native_allocation_settings", lambda: ensure_row(NA_TABLE)),
        ("promo_highlight", lambda: (promo.ensure_dirs(), promo._ensure_tables())),
        ("csv_viewer", csv_viewer.ensure_cv_settings),
        ("subtitle_extract", lambda: (subtitle_extract.ensure_se_settings(), subtitle_extract.reap_stale_running_jobs())),
        ("video_review", lambda: (video_review.ensure_vr_settings(), video_review.ensure_project_dirs(), video_review.reap_stale_running_jobs())),
        # Do not delete historical 43GB review workspaces during code cutover.
        # Maintenance cleanup requires a separately approved opt-in.
        ("video_review_batch_queue", batch_queue.start),
        ("video_review_workspace", lambda: video_review.prune_video_review_workspace(migrate_xlsx=True)
         if os.getenv("EVA_ALLOW_STARTUP_WORKSPACE_PRUNE") == "1" else {"skipped": True}),
        ("video_review_loadtest_cleanup", lambda: video_review.purge_loadtest_jobs()
         if os.getenv("EVA_ALLOW_STARTUP_WORKSPACE_PRUNE") == "1" else {"skipped": True}),
        ("video_edit", lambda: (video_edit.ensure_project_dirs(), video_edit._ensure_tables(), video_edit.ensure_stock_bgm(), video_edit.reap_stale_running_jobs())),
        ("xmp_creative", lambda: (xmp.ensure_xc_settings(), xmp.recover_stale_jobs_on_startup(), xmp.register_schedule_jobs())),
    ]


def run_startup_initialization() -> None:
    if not _run_lock.acquire(blocking=False):
        log.info("service=backend event=initialization_already_running pid=%s", os.getpid())
        return
    try:
        steps = _steps()
        mark_initialization_started([name for name, _ in steps])
        for name, operation in steps:
            try:
                operation()
            except Exception as exc:  # noqa: BLE001 - every independent step must continue.
                mark_initialization_step(name, status="failed", error=f"{type(exc).__name__}: {exc}")
                log.warning(
                    "service=backend event=initialization_step status=failed step=%s pid=%s error=%s",
                    name,
                    os.getpid(),
                    exc,
                )
            else:
                mark_initialization_step(name, status="ok")
                log.info("service=backend event=initialization_step status=ok step=%s pid=%s", name, os.getpid())
        mark_initialization_finished()
    finally:
        _run_lock.release()
