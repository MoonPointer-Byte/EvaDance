"""Agent Executor：只读自动执行；写操作需确认后执行。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException

from backend.plugins.agent_orchestrator.audit import persist_run
from backend.plugins.agent_orchestrator.planner import get_run, touch_run
from backend.plugins.agent_orchestrator.tools_catalog import get_tool, requires_write_confirmation
from backend.plugins.automation_native_allocation.routes import (
    NativeDryRunRequest,
    native_allocation_dry_run,
    native_allocation_meta,
)
from backend.plugins.tools_data_analysis.routes import meta as data_analysis_meta
from backend.plugins.tools_data_analysis.routes import preview as data_analysis_preview
from backend.plugins.tools_data_analysis.routes import sync as data_analysis_sync
from backend.plugins.tools_data_analysis.routes import SyncRequest as DataAnalysisSyncRequest
from backend.plugins.automation_auto_push.routes import meta as auto_push_meta
from backend.plugins.automation_auto_push.routes import preview as auto_push_preview
from backend.plugins.automation_auto_push.routes import run as auto_push_run
from backend.plugins.automation_auto_push.routes import PushRequest as AutoPushRequest
from backend.plugins.automation_promo_highlight.routes import meta as promo_highlight_meta
from backend.plugins.automation_promo_highlight.routes import jobs as promo_highlight_jobs
from backend.plugins.automation_promo_highlight.routes import job_detail as promo_highlight_job_detail
from backend.plugins.automation_promo_highlight.routes import confirm as promo_highlight_confirm
from backend.plugins.automation_promo_highlight.routes import job_brief as promo_highlight_brief
from backend.plugins.automation_promo_highlight.routes import apply_plan as promo_highlight_apply_plan
from backend.plugins.automation_promo_highlight.routes import ConfirmBody as PromoHighlightConfirmBody
from backend.plugins.automation_promo_highlight.routes import PlanBody as PromoHighlightPlanBody
from backend.plugins.automation_scheduler.routes import meta as scheduler_meta
from backend.plugins.automation_scheduler.routes import create_or_update_job as scheduler_upsert
from backend.plugins.automation_scheduler.routes import run_now as scheduler_run_now
from backend.plugins.automation_scheduler.routes import JobUpsert as SchedulerJobUpsert
from backend.plugins.tools_csv_viewer.routes import meta as csv_viewer_meta
from backend.plugins.tools_csv_viewer.routes import preview_path as csv_viewer_preview_path
from backend.plugins.tools_csv_viewer.routes import PreviewPathRequest as CsvPreviewPathRequest
from backend.plugins.tools_subtitle_extract.routes import meta as subtitle_extract_meta
from backend.plugins.tools_subtitle_extract.routes import jobs as subtitle_extract_jobs
from backend.plugins.tools_subtitle_extract.routes import job_detail as subtitle_extract_job_detail
from backend.plugins.tools_video_review.routes import meta as video_review_meta
from backend.plugins.tools_video_review.routes import jobs as video_review_jobs
from backend.plugins.tools_video_review.routes import job_detail as video_review_job_detail
from backend.plugins.tools_xmp_creative.routes import meta as xmp_creative_meta
from backend.plugins.tools_xmp_creative.routes import jobs as xmp_creative_jobs
from backend.plugins.tools_xmp_creative.routes import crawl as xmp_creative_crawl
from backend.plugins.tools_xmp_creative.routes import CrawlRequest as XmpCreativeCrawlRequest
from backend.plugins.tools_video_edit.routes import meta as video_edit_meta
from backend.plugins.tools_video_edit.routes import jobs as video_edit_jobs
from backend.plugins.tools_video_edit.routes import job_detail as video_edit_job_detail
from backend.plugins.tools_video_edit.routes import create_project as video_edit_create_project
from backend.plugins.tools_video_edit.routes import get_project as video_edit_get_project
from backend.plugins.tools_video_edit.routes import put_timeline as video_edit_put_timeline
from backend.plugins.tools_video_edit.routes import render as video_edit_render
from backend.plugins.tools_video_edit.routes import stock_bgm as video_edit_stock_bgm
from backend.plugins.tools_video_edit.routes import CreateProjectBody as VideoEditCreateProjectBody
from backend.plugins.tools_video_edit.routes import TimelineBody as VideoEditTimelineBody
from backend.plugins.tools_video_edit.routes import RenderBody as VideoEditRenderBody
from backend.routes.assignment import (
    AnalyzeRequest,
    ApplyRequest,
    PreviewWriteRequest,
    analyze,
    apply,
    preview_write,
)
from backend.routes.resources import automation_resources, build_tool_resources
from backend.routes.tools import BiScrapeRequest, FeishuScrapeRequest, bi_scrape, feishu_scrape


def _http_exc_detail(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, str):
        return detail
    return str(detail)


def _call_route(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, **kwargs)
    except HTTPException as exc:
        raise RuntimeError(_http_exc_detail(exc)) from exc


def _summarize_automation(data: dict[str, Any]) -> dict[str, Any]:
    modules = data.get("modules") or []
    dates: list[dict[str, Any]] = []
    for mod in modules:
        for d in (mod.get("dates") or [])[:5]:
            sessions = (d.get("sessions") or [])[:3]
            dates.append(
                {
                    "date": d.get("date"),
                    "session_count": d.get("session_count"),
                    "file_count": d.get("file_count"),
                    "sessions": [
                        {
                            "label": s.get("label"),
                            "run_no": s.get("run_no"),
                            "count": s.get("count"),
                            "folder": s.get("folder"),
                        }
                        for s in sessions
                    ],
                }
            )
    latest = dates[0]["date"] if dates else None
    return {
        "ok": True,
        "module_count": len(modules),
        "date_count": sum(len(m.get("dates") or []) for m in modules),
        "latest_date": latest,
        "recent_dates": dates,
        "summary": (
            f"自动化留痕 {len(dates)} 个近期日期"
            + (f"，最近 {latest}" if latest else "（暂无会话）")
        ),
    }


def _summarize_tools(data: dict[str, Any]) -> dict[str, Any]:
    sources = []
    for src in data.get("sources") or []:
        dates = (src.get("dates") or [])[:3]
        sources.append(
            {
                "code": src.get("code"),
                "name": src.get("name"),
                "file_count": src.get("file_count"),
                "recent_dates": [
                    {
                        "date": d.get("date"),
                        "file_count": d.get("file_count"),
                        "files": [
                            {"name": f.get("name"), "size_kb": f.get("size_kb")}
                            for f in (d.get("files") or [])[:5]
                        ],
                    }
                    for d in dates
                ],
            }
        )
    total = sum(int(s.get("file_count") or 0) for s in sources)
    return {
        "ok": True,
        "sources": sources,
        "summary": f"工具落盘文件共 {total} 个（按来源摘要）",
    }


def _summarize_analyze(raw: dict[str, Any]) -> dict[str, Any]:
    proposals = raw.get("proposals") or []
    skipped = raw.get("skipped") or []
    return {
        "ok": True,
        "summary": raw.get("summary") or f"生成 {len(proposals)} 条分配建议",
        "proposal_count": len(proposals),
        "skipped_count": len(skipped),
        "bi_rows": raw.get("bi_rows"),
        "feishu_rows": raw.get("feishu_rows"),
        "feishu_filter": raw.get("feishu_filter"),
        "optimizer_quotas": (raw.get("optimizer_quotas") or [])[:20],
        "group_quotas": (raw.get("group_quotas") or [])[:20],
        "proposals_preview": proposals[:15],
        "skipped_preview": skipped[:10],
        "audit_paths": raw.get("audit_paths"),
        "bi_period": raw.get("bi_period"),
    }


def _summarize_preview(raw: dict[str, Any]) -> dict[str, Any]:
    items = raw.get("previews") or raw.get("items") or raw.get("writes") or []
    if isinstance(raw, dict) and not items:
        for key in ("preview", "rows", "changes"):
            if isinstance(raw.get(key), list):
                items = raw[key]
                break
    count = len(items) if isinstance(items, list) else raw.get("count") or 0
    return {
        "ok": True,
        "summary": f"预览 {count} 条写回内容（未实际写入）",
        "count": count,
        "previews": items[:20] if isinstance(items, list) else items,
        "field_base_count": len(raw.get("field_bases") or []),
    }


def _summarize_apply(raw: dict[str, Any]) -> dict[str, Any]:
    updated = raw.get("updated", 0)
    skipped = raw.get("skipped", 0)
    errors = raw.get("errors") or []
    return {
        "ok": True,
        "summary": raw.get("message")
        or f"已写回飞书：更新 {updated} 条，跳过 {skipped} 条，错误 {len(errors)} 条",
        "updated": updated,
        "skipped": skipped,
        "error_count": len(errors),
        "errors_preview": errors[:10],
        "audit_path": raw.get("audit_path") or raw.get("audit_paths"),
    }


def _summarize_scrape(raw: dict[str, Any], label: str) -> dict[str, Any]:
    return {
        "ok": bool(raw.get("ok", True)),
        "empty": raw.get("empty"),
        "path": raw.get("path"),
        "row_count": raw.get("row_count"),
        "preview_count": raw.get("preview_count"),
        "columns": (raw.get("columns") or [])[:30],
        "message": raw.get("message"),
        "summary": raw.get("message")
        or f"{label}完成：{raw.get('row_count', 0)} 行"
        + (f"，已落盘 {raw.get('path')}" if raw.get("path") else ""),
    }


def _default_bi_dates(args: dict[str, Any]) -> tuple[str, str]:
    end = args.get("end_date") or date.today().isoformat()
    start = args.get("start_date")
    if not start:
        start = (date.fromisoformat(end) - timedelta(days=6)).isoformat()
    return str(start), str(end)


def _last_complete_week() -> tuple[str, str]:
    today = date.today()
    weekday = today.weekday()  # Mon=0
    end = today - timedelta(days=weekday + 1)
    start = end - timedelta(days=6)
    return start.isoformat(), end.isoformat()


def _summarize_native_meta(raw: dict[str, Any]) -> dict[str, Any]:
    conn = raw.get("connections") or {}
    ready = all(bool(conn.get(k)) for k in ("satori", "dashboard", "feishu"))
    return {
        "ok": True,
        "summary": (
            "端原生剧目分配已就绪（只读 dry-run，不写飞书）"
            if ready
            else "端原生剧目分配未就绪：请检查 NATIVE_* / Satori / 飞书配置"
        ),
        "mode": raw.get("mode"),
        "write_enabled": raw.get("write_enabled"),
        "snapshot_date": raw.get("snapshot_date"),
        "connections": conn,
        "rules": raw.get("rules"),
        "groups": {k: len(v or []) for k, v in (raw.get("groups") or {}).items()},
    }


def _summarize_native_dry_run(raw: dict[str, Any]) -> dict[str, Any]:
    summary = raw.get("summary") or {}
    groups = raw.get("groups") or []
    rows = raw.get("rows") or []
    preview = [
        {
            "drama_name": r.get("drama_name"),
            "drama_id": r.get("drama_id"),
            "pool": r.get("pool"),
            "suggested_group": r.get("suggested_group"),
            "effective_spend": r.get("effective_spend"),
            "already_assigned": r.get("already_assigned"),
        }
        for r in rows[:20]
        if isinstance(r, dict)
    ]
    return {
        "ok": bool(raw.get("ok", True)),
        "summary": (
            f"端原生 dry-run：可分配 {summary.get('eligible', 0)} 条，"
            f"已分配跳过 {summary.get('already_assigned', 0)} 条；"
            f"比例池 {summary.get('proportional', 0)} / 均分池 {summary.get('equal', 0)}。"
            "未写入飞书。"
        ),
        "write_performed": raw.get("write_performed", False),
        "snapshot_date": raw.get("snapshot_date"),
        "periods": raw.get("periods"),
        "source_rows": raw.get("source_rows"),
        "counts": summary,
        "groups": [
            {
                "group": g.get("group"),
                "revenue": g.get("revenue"),
                "share": g.get("share"),
                "total_quota": g.get("total_quota"),
            }
            for g in groups
            if isinstance(g, dict)
        ],
        "anomalies": raw.get("anomalies") or {},
        "rows_preview": preview,
        "rows_total": len(rows),
    }


def invoke_tool(
    name: str,
    args: dict[str, Any] | None,
    context: dict[str, Any],
    *,
    allow_write: bool = False,
) -> dict[str, Any]:
    """执行单个工具；返回可序列化摘要。副作用：可能写入 context。"""
    args = dict(args or {})
    meta = get_tool(name)
    if not meta:
        raise RuntimeError(f"未知工具: {name}")

    risk = meta.get("risk", "read")
    if requires_write_confirmation(name, str(risk)) and not allow_write:
        return {
            "ok": False,
            "needs_confirmation": True,
            "summary": "写操作需你确认后才会执行（不会自动写入外部系统）",
        }

    if name == "resources.automation_sessions":
        return _summarize_automation(_call_route(automation_resources))

    if name == "resources.tools_files":
        return _summarize_tools(build_tool_resources(isolate_video_review=False))

    if name == "assignment.analyze":
        req = AnalyzeRequest(
            strategy=str(args.get("strategy") or "optimizer_weight"),
            assignment_date=args.get("assignment_date"),
            previous_start_date=args.get("previous_start_date"),
            previous_end_date=args.get("previous_end_date"),
            start_date=args.get("start_date"),
            end_date=args.get("end_date"),
            cycle=str(args.get("cycle") or "累计"),
            language=args.get("language"),
        )
        raw = _call_route(analyze, req)
        context["last_analyze"] = raw
        return _summarize_analyze(raw)

    if name == "assignment.preview_write":
        last = context.get("last_analyze") or {}
        assignments = args.get("assignments") or last.get("proposals") or []
        if not assignments:
            raise RuntimeError("预览写回需要 assignments；请先执行 assignment.analyze，或在参数中传入")
        req = PreviewWriteRequest(
            assignment_date=args.get("assignment_date") or last.get("assignment_date"),
            field_bases=args.get("field_bases") or last.get("field_bases"),
            analysis_context=args.get("analysis_context") or last.get("analysis_context"),
            bi_period=args.get("bi_period") or last.get("bi_period"),
            assignments=list(assignments),
        )
        raw = _call_route(preview_write, req)
        return _summarize_preview(raw if isinstance(raw, dict) else {"preview": raw})

    if name == "assignment.apply":
        last = context.get("last_analyze") or {}
        assignments = args.get("assignments") or last.get("proposals") or []
        if not assignments:
            raise RuntimeError("写回飞书需要 assignments；请先执行 assignment.analyze 并确认分配结果")
        req = ApplyRequest(
            optimizer_field=str(args.get("optimizer_field") or last.get("optimizer_field") or "优化师"),
            assignment_date=args.get("assignment_date") or last.get("assignment_date"),
            field_bases=args.get("field_bases") or last.get("field_bases"),
            analysis_context=args.get("analysis_context") or last.get("analysis_context"),
            bi_period=args.get("bi_period") or last.get("bi_period"),
            assignments=list(assignments),
        )
        raw = _call_route(apply, req)
        return _summarize_apply(raw if isinstance(raw, dict) else {"message": str(raw)})

    if name == "tools.bi_scrape":
        start, end = _default_bi_dates(args)
        body_kwargs: dict[str, Any] = {
            "start_date": start,
            "end_date": end,
            "cycle": args.get("cycle") or "累计",
            "persist": bool(args.get("persist", True)),
        }
        if args.get("appcodes"):
            body_kwargs["appcodes"] = args["appcodes"]
        if args.get("dashboard_url"):
            body_kwargs["dashboard_url"] = args["dashboard_url"]
        if args.get("dashboard_id") is not None:
            body_kwargs["dashboard_id"] = args["dashboard_id"]
        body = BiScrapeRequest(**body_kwargs)
        raw = _call_route(bi_scrape, body)
        return _summarize_scrape(raw, "BI 抓取")

    if name == "tools.feishu_scrape":
        body = FeishuScrapeRequest(persist=bool(args.get("persist", True)))
        raw = _call_route(feishu_scrape, body)
        return _summarize_scrape(raw, "飞书同步")

    if name == "native_allocation.meta":
        raw = _call_route(native_allocation_meta)
        return _summarize_native_meta(raw if isinstance(raw, dict) else {})

    if name == "native_allocation.dry_run":
        week_start, week_end = _last_complete_week()
        req = NativeDryRunRequest(
            revenue_start=args.get("revenue_start") or week_start,
            revenue_end=args.get("revenue_end") or week_end,
            cumulative_start=args.get("cumulative_start") or "2026-04-01",
            cumulative_end=args.get("cumulative_end") or date.today().isoformat(),
        )
        raw = _call_route(native_allocation_dry_run, req)
        return _summarize_native_dry_run(raw if isinstance(raw, dict) else {})

    if name == "data_analysis.meta":
        raw = _call_route(data_analysis_meta)
        return {
            "ok": True,
            "summary": (
                f"数据分析：状态 {raw.get('last_status') or '未同步'}，"
                f"行数 {raw.get('last_row_count') or 0}，上次 {raw.get('last_sync_at') or '-'}"
            ),
            **{k: raw.get(k) for k in ("default_source", "last_status", "last_row_count", "last_sync_at", "sync_cron")},
        }

    if name == "data_analysis.sync":
        start_raw = args.get("start_date")
        end_raw = args.get("end_date")
        start_d = date.fromisoformat(str(start_raw)) if start_raw else None
        end_d = date.fromisoformat(str(end_raw)) if end_raw else None
        req = DataAnalysisSyncRequest(
            force=bool(args.get("force") or False),
            start_date=start_d,
            end_date=end_d,
        )
        raw = _call_route(data_analysis_sync, req)
        return {
            "ok": bool(raw.get("ok", True)),
            "summary": raw.get("summary") or "同步完成",
            "status": raw.get("status"),
            "was_update": raw.get("was_update"),
            "row_count": raw.get("row_count"),
        }

    if name == "data_analysis.preview":
        raw = _call_route(data_analysis_preview, limit=int(args.get("limit") or 20))
        return {
            "ok": True,
            "summary": f"数据分析预览 {raw.get('count') or 0} 行",
            "count": raw.get("count"),
            "source": raw.get("source"),
            "items_preview": (raw.get("items") or [])[:5],
        }

    if name == "auto_push.meta":
        raw = _call_route(auto_push_meta)
        return {
            "ok": True,
            "summary": (
                f"自动推送：接收人 {len(raw.get('recipients') or [])}，"
                f"Cron {raw.get('push_cron')}，上次 {raw.get('last_status') or '-'}"
            ),
            **{k: raw.get(k) for k in ("recipients", "push_cron", "last_status", "last_push_at", "enabled")},
        }

    if name == "auto_push.preview":
        raw = _call_route(auto_push_preview, AutoPushRequest())
        return {
            "ok": True,
            "summary": f"推送预览（{raw.get('row_count') or 0} 行数据），未发送",
            "message": (raw.get("message") or "")[:1500],
            "recipients": raw.get("recipients"),
        }

    if name == "auto_push.run":
        dry = bool(args.get("dry_run") or False)
        raw = _call_route(auto_push_run, AutoPushRequest(dry_run=dry))
        return {
            "ok": bool(raw.get("ok", True)),
            "summary": raw.get("summary") or "推送完成",
            "status": raw.get("status"),
            "sent": raw.get("sent"),
            "errors": raw.get("errors"),
            "write_performed": not dry and bool(raw.get("ok")),
        }

    if name == "promo_highlight.meta":
        raw = _call_route(promo_highlight_meta)
        return {
            "ok": True,
            "summary": (
                f"宣传片精彩集锦：ffmpeg={'可用' if raw.get('ffmpeg_available') else '缺失'}，"
                f"最近任务 {len(raw.get('jobs') or [])} 条"
            ),
            "ffmpeg_available": raw.get("ffmpeg_available"),
            "defaults": raw.get("defaults"),
            "jobs": (raw.get("jobs") or [])[:8],
        }

    if name == "promo_highlight.list_jobs":
        limit = args.get("limit")
        raw = _call_route(promo_highlight_jobs, limit=int(limit or 30))
        items = raw.get("items") or []
        return {"ok": True, "summary": f"宣传片任务 {len(items)} 条", "items": items[:20]}

    if name == "promo_highlight.get_job":
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            raise RuntimeError("promo_highlight.get_job 需要 job_id")
        raw = _call_route(promo_highlight_job_detail, job_id)
        return {
            "ok": True,
            "summary": (
                f"任务 {raw.get('job_id')} · {raw.get('status')}"
                + (f" · 高光 {len(raw.get('highlights') or [])} 段" if raw.get("highlights") else "")
            ),
            **{
                k: raw.get(k)
                for k in (
                    "job_id",
                    "status",
                    "title",
                    "highlights",
                    "project_id",
                    "export_job_id",
                    "export_path",
                    "error_summary",
                )
            },
        }

    if name == "promo_highlight.get_brief":
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            raise RuntimeError("promo_highlight.get_brief 需要 job_id")
        raw = _call_route(promo_highlight_brief, job_id)
        return {
            "ok": True,
            "summary": (
                f"Brief {job_id} · 候选 {len(raw.get('candidates') or [])} · "
                f"目标 {raw.get('target_duration')}s"
            ),
            "brief": raw,
        }

    if name == "promo_highlight.apply_plan":
        job_id = str(args.get("job_id") or "").strip()
        plan = args.get("plan") if isinstance(args.get("plan"), dict) else {}
        if not job_id:
            raise RuntimeError("promo_highlight.apply_plan 需要 job_id")
        if not plan:
            raise RuntimeError("promo_highlight.apply_plan 需要 plan")
        body = PromoHighlightPlanBody(plan=plan)
        raw = _call_route(promo_highlight_apply_plan, job_id, body)
        return {
            "ok": True,
            "summary": (
                f"已应用排片方案 {raw.get('job_id')} · 高光 {len(raw.get('highlights') or [])} 段 · "
                f"{raw.get('status')}"
            ),
            "job_id": raw.get("job_id"),
            "status": raw.get("status"),
            "highlights": raw.get("highlights"),
            "plan_meta": raw.get("plan_meta"),
            "write_performed": True,
        }

    if name == "promo_highlight.confirm":
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            raise RuntimeError("promo_highlight.confirm 需要 job_id")
        body = PromoHighlightConfirmBody(highlights=args.get("highlights"))
        raw = _call_route(promo_highlight_confirm, job_id, body)
        return {
            "ok": True,
            "summary": f"已确认并开始渲染宣传片任务 {raw.get('job_id')} · {raw.get('status')}",
            "job_id": raw.get("job_id"),
            "status": raw.get("status"),
            "project_id": raw.get("project_id"),
            "write_performed": True,
        }

    if name == "csv_viewer.meta":
        raw = _call_route(csv_viewer_meta)
        files = raw.get("files") or []
        return {
            "ok": True,
            "summary": f"CSV 预览器：近期文件 {len(files)}，默认最多 {raw.get('max_preview_rows')} 行",
            "max_preview_rows": raw.get("max_preview_rows"),
            "default_encoding": raw.get("default_encoding"),
            "files_preview": files[:8],
        }

    if name == "csv_viewer.preview_path":
        path = str(args.get("path") or "").strip()
        if not path:
            raise RuntimeError("csv_viewer.preview_path 需要 path（相对 data/）")
        raw = _call_route(
            csv_viewer_preview_path,
            CsvPreviewPathRequest(
                path=path,
                encoding=args.get("encoding"),
                max_rows=args.get("max_rows"),
            ),
        )
        return {
            "ok": True,
            "summary": f"预览 {raw.get('filename') or path} · {raw.get('preview_count') or 0}/{raw.get('row_count') or 0} 行",
            "columns": raw.get("columns"),
            "rows_preview": (raw.get("rows") or [])[:5],
            "truncated": raw.get("truncated"),
        }

    if name == "subtitle_extract.meta":
        raw = _call_route(subtitle_extract_meta)
        jobs = raw.get("jobs") or []
        return {
            "ok": True,
            "summary": (
                f"字幕提取：近期任务 {len(jobs)}，模型 {raw.get('asr_model')}，"
                f"{'已配置 Key' if raw.get('has_asr_api_key') else '未配置 Key'}，"
                f"ffmpeg={'可用' if raw.get('ffmpeg_available') else '不可用'}"
            ),
            "asr_model": raw.get("asr_model"),
            "has_asr_api_key": raw.get("has_asr_api_key"),
            "ffmpeg_available": raw.get("ffmpeg_available"),
            "jobs_preview": jobs[:8],
        }

    if name == "subtitle_extract.list_jobs":
        limit = args.get("limit")
        raw = _call_route(subtitle_extract_jobs, limit=int(limit or 30))
        items = raw.get("items") or []
        return {
            "ok": True,
            "summary": f"字幕任务 {len(items)} 条",
            "items": items[:20],
        }

    if name == "subtitle_extract.get_job":
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            raise RuntimeError("subtitle_extract.get_job 需要 job_id")
        raw = _call_route(subtitle_extract_job_detail, job_id)
        return {
            "ok": True,
            "summary": (
                f"任务 {raw.get('job_id')} · {raw.get('status')} · "
                f"{raw.get('segment_count') or 0} 段 · {(raw.get('text') or '')[:80]}"
            ),
            "job_id": raw.get("job_id"),
            "status": raw.get("status"),
            "language": raw.get("language"),
            "segment_count": raw.get("segment_count"),
            "artifact_dir": raw.get("artifact_dir"),
            "text_preview": (raw.get("text") or "")[:500],
            "srt_preview": (raw.get("srt_preview") or "")[:800],
        }

    if name == "video_review.meta":
        raw = _call_route(video_review_meta)
        jobs = raw.get("jobs") or []
        return {
            "ok": True,
            "summary": (
                f"视频审核：近期任务 {len(jobs)}，模型 {raw.get('model_name')}，"
                f"{'已配置 Key' if raw.get('has_api_key') else '未配置 Key'}，"
                f"ffmpeg={'可用' if raw.get('ffmpeg_available') else '不可用'}"
            ),
            "model_name": raw.get("model_name"),
            "has_api_key": raw.get("has_api_key"),
            "ffmpeg_available": raw.get("ffmpeg_available"),
            "jobs_preview": jobs[:8],
        }

    if name == "video_review.list_jobs":
        limit = args.get("limit")
        raw = _call_route(video_review_jobs, limit=int(limit or 30))
        items = raw.get("items") or []
        return {
            "ok": True,
            "summary": f"视频审核任务 {len(items)} 条",
            "items": items[:20],
        }

    if name == "video_review.get_job":
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            raise RuntimeError("video_review.get_job 需要 job_id")
        raw = _call_route(video_review_job_detail, job_id)
        reports = raw.get("report_paths") or []
        return {
            "ok": True,
            "summary": (
                f"任务 {raw.get('job_id')} · {raw.get('status')} · "
                f"{raw.get('video_count') or 0} 集 · 报告 {len(reports)} 份"
            ),
            "job_id": raw.get("job_id"),
            "status": raw.get("status"),
            "video_count": raw.get("video_count"),
            "report_paths": reports,
            "error_summary": raw.get("error_summary"),
            "logs_tail": (raw.get("logs") or [])[-30:],
        }

    if name == "xmp_creative.meta":
        raw = _call_route(xmp_creative_meta)
        jobs = raw.get("jobs") or []
        return {
            "ok": True,
            "summary": (
                f"XMP 创意：{'已配置' if raw.get('api_ready') else '未配置密钥'}，"
                f"近期任务 {len(jobs)}"
            ),
            "api_ready": raw.get("api_ready"),
            "jobs_preview": jobs[:8],
        }

    if name == "xmp_creative.list_jobs":
        limit = args.get("limit")
        raw = _call_route(xmp_creative_jobs, limit=int(limit or 30))
        items = raw.get("items") or []
        return {
            "ok": True,
            "summary": f"XMP 拉取任务 {len(items)} 条",
            "items": items[:20],
        }

    if name == "xmp_creative.crawl":
        from datetime import date, timedelta

        end = args.get("end_date") or date.today().isoformat()
        start = args.get("start_date")
        if not start:
            days = max(1, min(int(args.get("lookback_days") or 7), 30))
            start = (date.today() - timedelta(days=days - 1)).isoformat()
        body = XmpCreativeCrawlRequest(
            start_date=str(start)[:10],
            end_date=str(end)[:10],
            folder_type=args.get("folder_type"),
            video_only=False,
        )
        raw = _call_route(xmp_creative_crawl, body)
        return {
            "ok": True,
            "summary": (
                f"已按 API 拉取 XMP 素材 {raw.get('count') or 0} 条"
                if raw.get("status") != "running"
                else f"已开始后台拉取任务 {raw.get('job_id')}"
            ),
            "job_id": raw.get("job_id"),
            "count": raw.get("count"),
            "status": raw.get("status"),
            "artifact_json": raw.get("artifact_json"),
            "sample": (raw.get("items") or [])[:5],
        }

    if name == "video_edit.meta":
        raw = _call_route(video_edit_meta)
        stock = raw.get("stock_bgm") or []
        return {
            "ok": True,
            "summary": (
                f"视频剪辑：工程 {len(raw.get('projects') or [])}，"
                f"任务 {len(raw.get('jobs') or [])}，"
                f"ffmpeg={'可用' if raw.get('ffmpeg_available') else '不可用'}，"
                f"并发 {raw.get('running_count')}/{raw.get('max_concurrent')}，"
                f"内置配乐 {len(stock)}，"
                f"过渡 {len(raw.get('transitions') or [])} 种"
            ),
            "ffmpeg_available": raw.get("ffmpeg_available"),
            "projects": (raw.get("projects") or [])[:10],
            "jobs": (raw.get("jobs") or [])[:10],
            "stock_bgm": stock[:10],
            "transitions": raw.get("transitions") or [],
        }

    if name == "video_edit.list_stock_bgm":
        raw = _call_route(video_edit_stock_bgm)
        items = raw.get("items") or []
        return {
            "ok": True,
            "summary": f"内置配乐 {len(items)} 首（写入 audio_track.asset_id）",
            "items": items,
        }

    if name == "video_edit.create_project":
        body = VideoEditCreateProjectBody(
            title=str(args.get("title") or "未命名工程"),
            width=int(args.get("width") or 1080),
            height=int(args.get("height") or 1920),
            fps=int(args.get("fps") or 25),
        )
        raw = _call_route(video_edit_create_project, body)
        return {
            "ok": True,
            "summary": f"已创建工程 {raw.get('project_id')} · {raw.get('title')}",
            "project_id": raw.get("project_id"),
            "title": raw.get("title"),
        }

    if name == "video_edit.get_project":
        project_id = str(args.get("project_id") or "").strip()
        if not project_id:
            raise RuntimeError("video_edit.get_project 需要 project_id")
        raw = _call_route(video_edit_get_project, project_id)
        return {
            "ok": True,
            "summary": (
                f"工程 {raw.get('project_id')} · 片段 {len(raw.get('video_track') or [])} · "
                f"字幕 {len(raw.get('text_track') or [])}"
            ),
            "project": raw,
        }

    if name == "video_edit.set_timeline":
        project_id = str(args.get("project_id") or "").strip()
        if not project_id:
            raise RuntimeError("video_edit.set_timeline 需要 project_id")
        body = VideoEditTimelineBody(
            fps=args.get("fps"),
            width=args.get("width"),
            height=args.get("height"),
            video_track=list(args.get("video_track") or []),
            audio_track=list(args.get("audio_track") or []),
            text_track=list(args.get("text_track") or []),
        )
        raw = _call_route(video_edit_put_timeline, project_id, body)
        return {
            "ok": True,
            "summary": (
                f"已更新时间线 · 视频片段 {len(raw.get('video_track') or [])} · "
                f"字幕 {len(raw.get('text_track') or [])}"
            ),
            "project_id": raw.get("project_id"),
            "video_track": raw.get("video_track"),
            "audio_track": raw.get("audio_track"),
            "text_track": raw.get("text_track"),
        }

    if name == "video_edit.render":
        project_id = str(args.get("project_id") or "").strip()
        if not project_id:
            raise RuntimeError("video_edit.render 需要 project_id")
        raw = _call_route(video_edit_render, VideoEditRenderBody(project_id=project_id))
        job_id = str(raw.get("job_id") or "").strip()
        preview = f"/api/tools/video-edit/jobs/{job_id}/file" if job_id else ""
        return {
            "ok": True,
            "summary": (
                f"已开始渲染 · job {job_id}"
                + (f" · 成片预览 {preview}" if preview else "")
            ),
            "job_id": job_id or raw.get("job_id"),
            "project_id": raw.get("project_id"),
            "status": raw.get("status"),
            "preview_url": preview or None,
        }

    if name == "video_edit.get_job":
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            raise RuntimeError("video_edit.get_job 需要 job_id")
        raw = _call_route(video_edit_job_detail, job_id)
        status = str(raw.get("status") or "")
        preview = f"/api/tools/video-edit/jobs/{job_id}/file"
        done = status.lower() in ("success", "succeeded", "exported")
        dur = raw.get("duration_sec")
        dur_txt = f" · {dur}s" if isinstance(dur, (int, float)) and dur > 0 else ""
        size_txt = ""
        if raw.get("width") and raw.get("height"):
            size_txt = f" · {raw.get('width')}x{raw.get('height')}"
        return {
            "ok": True,
            "summary": (
                f"渲染任务 {raw.get('job_id')} · {status}"
                + dur_txt
                + size_txt
                + (f" · 成片预览 {preview}" if done else "")
                + (f" · 文件 {raw.get('export_name')}" if raw.get("export_name") else "")
            ),
            "job_id": raw.get("job_id"),
            "status": raw.get("status"),
            "export_name": raw.get("export_name"),
            "duration_sec": raw.get("duration_sec"),
            "width": raw.get("width"),
            "height": raw.get("height"),
            "preview_url": preview if done else None,
            "error_summary": raw.get("error_summary"),
            "logs_tail": (raw.get("logs") or [])[-30:],
        }

    if name == "video_edit.list_jobs":
        limit = args.get("limit")
        raw = _call_route(video_edit_jobs, limit=int(limit or 30))
        items = raw.get("items") or []
        return {"ok": True, "summary": f"渲染任务 {len(items)} 条", "items": items[:20]}

    if name == "scheduler.meta":
        raw = _call_route(scheduler_meta)
        jobs = raw.get("jobs") or []
        return {
            "ok": True,
            "summary": f"定时调度：自定义任务 {len(jobs)}，平台 job {len(raw.get('platform_jobs') or [])}",
            "jobs": jobs,
            "platform_jobs": (raw.get("platform_jobs") or [])[:20],
            "pipelines": raw.get("pipelines"),
        }

    if name == "scheduler.upsert_job":
        code = str(args.get("code") or "").strip()
        if not code:
            raise RuntimeError("scheduler.upsert_job 需要 code")
        raw = _call_route(
            scheduler_upsert,
            SchedulerJobUpsert(
                code=code,
                name=args.get("name"),
                pipeline_kind=args.get("pipeline_kind"),
                cron_expr=args.get("cron_expr"),
                enabled=args.get("enabled"),
                args=args.get("args"),
            ),
        )
        return {
            "ok": True,
            "summary": raw.get("summary") or f"任务 {code} 已保存",
            "item": raw.get("item"),
            "write_performed": True,
        }

    if name == "scheduler.run_now":
        code = str(args.get("code") or "").strip()
        if not code:
            raise RuntimeError("scheduler.run_now 需要 code")
        raw = _call_route(scheduler_run_now, code)
        return {
            "ok": bool(raw.get("ok", True)),
            "summary": raw.get("summary") or "执行完成",
            "status": raw.get("status"),
            "write_performed": True,
        }

    raise RuntimeError(f"尚未实现工具: {name}")


def _store_context(run: dict[str, Any], context: dict[str, Any]) -> None:
    last = context.get("last_analyze") or {}
    apply_payload = None
    if last:
        apply_payload = {
            "assignments": last.get("proposals") or [],
            "field_bases": last.get("field_bases"),
            "analysis_context": last.get("analysis_context"),
            "bi_period": last.get("bi_period"),
            "assignment_date": last.get("assignment_date"),
            "optimizer_field": last.get("optimizer_field"),
        }
    run["context"] = {
        "has_analyze": bool(last),
        "last_analyze_summary": _summarize_analyze(last) if last else None,
        # 持久化写回所需最小字段，重启后仍可 confirm
        "apply_payload": apply_payload,
    }
    run["_private"] = {"last_analyze": last or None}


def _load_context(run: dict[str, Any]) -> dict[str, Any]:
    private = run.setdefault("_private", {})
    context: dict[str, Any] = {}
    if private.get("last_analyze"):
        context["last_analyze"] = private["last_analyze"]
        return context
    payload = (run.get("context") or {}).get("apply_payload")
    if isinstance(payload, dict) and payload.get("assignments") is not None:
        # 从持久化 payload 还原 invoke_tool 所需结构
        context["last_analyze"] = {
            "proposals": payload.get("assignments") or [],
            "field_bases": payload.get("field_bases"),
            "analysis_context": payload.get("analysis_context"),
            "bi_period": payload.get("bi_period"),
            "assignment_date": payload.get("assignment_date"),
            "optimizer_field": payload.get("optimizer_field"),
        }
        private["last_analyze"] = context["last_analyze"]
    return context


def _finalize_status(run: dict[str, Any], *, executed: int, any_failed: bool, any_awaiting: bool) -> None:
    if any_failed:
        run["status"] = "failed"
        run["execution_note"] = (
            f"执行结束：部分步骤失败（已完成 {executed} 步）。"
            + (" 仍有写操作待确认。" if any_awaiting else "")
        )
    elif any_awaiting:
        run["status"] = "awaiting_confirmation"
        run["execution_note"] = (
            f"只读步骤已完成（{executed} 步）。写飞书步骤需你确认后才会执行。"
        )
    else:
        run["status"] = "succeeded"
        run["execution_note"] = f"全部步骤完成（{executed} 步）。"


def execute_run(run_id: str) -> dict[str, Any] | None:
    """执行计划中的只读步骤；写操作进入 awaiting_confirmation。"""
    run = get_run(run_id)
    if not run:
        return None

    plan = run.setdefault("plan", {})
    steps = plan.setdefault("steps", [])
    context = _load_context(run)

    run["status"] = "running"
    run["execution_note"] = "正在执行只读工具…"
    touch_run(run)

    any_failed = False
    any_awaiting = False
    executed = 0

    for step in steps:
        status = step.get("status")
        if status in (
            "succeeded",
            "awaiting_confirmation",
            "cancelled",
            "skipped_needs_confirmation",
        ):
            if status == "awaiting_confirmation":
                any_awaiting = True
            continue

        tool = step.get("tool") or ""
        meta = get_tool(tool) or {}
        risk = step.get("risk") or meta.get("risk", "read")

        if requires_write_confirmation(str(tool), str(risk)):
            step["status"] = "awaiting_confirmation"
            step["result"] = {
                "ok": False,
                "needs_confirmation": True,
                "summary": "等待确认后再执行写操作",
            }
            step["error"] = None
            any_awaiting = True
            continue

        step["status"] = "running"
        step["error"] = None
        touch_run(run)
        try:
            result = invoke_tool(tool, step.get("args") or {}, context, allow_write=False)
            if result.get("needs_confirmation"):
                step["status"] = "awaiting_confirmation"
                step["result"] = result
                any_awaiting = True
            else:
                step["status"] = "succeeded"
                step["result"] = result
                executed += 1
        except Exception as exc:  # noqa: BLE001
            any_failed = True
            step["status"] = "failed"
            step["error"] = str(exc)
            step["result"] = {"ok": False, "summary": str(exc)}

    _store_context(run, context)
    _finalize_status(run, executed=executed, any_failed=any_failed, any_awaiting=any_awaiting)
    touch_run(run)
    path = persist_run(run, event="execute")
    if path:
        run["audit_path"] = path
    return run


def confirm_run(run_id: str, step_ids: list[str] | None = None) -> dict[str, Any] | None:
    """确认并执行写操作步骤。"""
    run = get_run(run_id)
    if not run:
        return None

    plan = run.setdefault("plan", {})
    steps = plan.setdefault("steps", [])
    context = _load_context(run)
    wanted = set(step_ids) if step_ids else None

    targets = [
        s
        for s in steps
        if s.get("status") == "awaiting_confirmation"
        and (wanted is None or s.get("id") in wanted)
    ]
    if not targets:
        raise RuntimeError("没有待确认的写操作步骤")

    run["status"] = "running"
    run["execution_note"] = "已确认，正在执行写操作…"
    touch_run(run)

    any_failed = False
    executed = 0

    for step in targets:
        step["status"] = "running"
        step["error"] = None
        touch_run(run)
        try:
            result = invoke_tool(
                step.get("tool") or "",
                step.get("args") or {},
                context,
                allow_write=True,
            )
            step["status"] = "succeeded"
            step["result"] = result
            executed += 1
        except Exception as exc:  # noqa: BLE001
            any_failed = True
            step["status"] = "failed"
            step["error"] = str(exc)
            step["result"] = {"ok": False, "summary": str(exc)}

    _store_context(run, context)

    still_awaiting = any(s.get("status") == "awaiting_confirmation" for s in steps)
    if any_failed:
        run["status"] = "failed"
        run["execution_note"] = f"写操作部分失败（成功 {executed} 步）。"
    elif still_awaiting:
        run["status"] = "awaiting_confirmation"
        run["execution_note"] = f"已确认执行 {executed} 步写操作；仍有步骤待确认。"
    else:
        run["status"] = "succeeded"
        run["execution_note"] = f"写操作已确认并完成（{executed} 步）。"

    touch_run(run)
    path = persist_run(run, event="confirm")
    if path:
        run["audit_path"] = path
    return run


def cancel_writes(run_id: str, step_ids: list[str] | None = None) -> dict[str, Any] | None:
    """取消待确认的写操作（标记 cancelled，不执行）。"""
    run = get_run(run_id)
    if not run:
        return None

    steps = (run.get("plan") or {}).get("steps") or []
    wanted = set(step_ids) if step_ids else None
    cancelled = 0
    for step in steps:
        if step.get("status") != "awaiting_confirmation":
            continue
        if wanted is not None and step.get("id") not in wanted:
            continue
        step["status"] = "cancelled"
        step["error"] = None
        step["result"] = {
            "ok": False,
            "cancelled": True,
            "summary": "已取消，未写入飞书",
        }
        cancelled += 1

    if cancelled == 0:
        raise RuntimeError("没有可取消的待确认步骤")

    still_awaiting = any(s.get("status") == "awaiting_confirmation" for s in steps)
    any_failed = any(s.get("status") == "failed" for s in steps)
    if still_awaiting:
        run["status"] = "awaiting_confirmation"
        run["execution_note"] = f"已取消 {cancelled} 步写操作；仍有步骤待确认。"
    elif any_failed:
        run["status"] = "failed"
        run["execution_note"] = f"已取消 {cancelled} 步写操作；存在失败步骤。"
    else:
        run["status"] = "succeeded"
        run["execution_note"] = f"已取消 {cancelled} 步写操作，未写入飞书。"

    touch_run(run)
    path = persist_run(run, event="cancel")
    if path:
        run["audit_path"] = path
    return run
