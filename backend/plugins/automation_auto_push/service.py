"""自动推送：读取数据分析结果 → 格式化 → 飞书 IM。"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from typing import Any

from backend.db import ensure_schema, execute, fetchall, fetchone
from backend.plugins.tools_data_analysis.service import (
    ALLOWED_FACT_TABLES,
    DEFAULT_SOURCE_CODE,
    ensure_default_source,
    list_sources,
    query_preview,
)
from backend.services.job_scheduler import upsert_cron_job

logger = logging.getLogger(__name__)

DEFAULT_RULE_CODE = "daily_drama_summary"


def _as_list_json(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except Exception:  # noqa: BLE001
        return []


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _to_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    text = str(value).strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise RuntimeError(f"无效日期: {value}") from exc


def _feishu_creds() -> tuple[str, str]:
    app_id = (os.getenv("AUTO_PUSH_FEISHU_APP_ID") or os.getenv("FEISHU_APP_ID") or "").strip()
    app_secret = (os.getenv("AUTO_PUSH_FEISHU_APP_SECRET") or os.getenv("FEISHU_APP_SECRET") or "").strip()
    if not app_id or not app_secret:
        raise RuntimeError("缺少飞书凭证：AUTO_PUSH_FEISHU_APP_ID/SECRET 或 FEISHU_APP_ID/SECRET")
    return app_id, app_secret


def _validate_source_code(source_code: str) -> str:
    code = (source_code or "").strip()
    if not code:
        raise RuntimeError("数据源不能为空")
    if code not in ALLOWED_FACT_TABLES:
        raise RuntimeError(f"不支持的数据源: {code}（可选：{', '.join(ALLOWED_FACT_TABLES)}）")
    row = fetchone("SELECT code FROM da_sources WHERE code = %s", (code,))
    if not row:
        raise RuntimeError(f"数据源不存在: {code}")
    return code


def ensure_default_rule() -> dict[str, Any]:
    ensure_schema()
    ensure_default_source()
    row = fetchone("SELECT * FROM ap_push_rules WHERE code = %s", (DEFAULT_RULE_CODE,))
    recipients = []
    raw = (os.getenv("AUTO_PUSH_RECIPIENTS") or "").strip()
    if raw:
        recipients = [x.strip() for x in raw.replace(";", ",").split(",") if x.strip()]
    if row:
        # 旧规则若绑了已删除/非法源，回落到默认源
        sc = str(row.get("source_code") or "")
        if sc and sc not in ALLOWED_FACT_TABLES:
            execute(
                "UPDATE ap_push_rules SET source_code=%s, updated_at=%s WHERE code=%s",
                (DEFAULT_SOURCE_CODE, _now(), DEFAULT_RULE_CODE),
            )
            return fetchone("SELECT * FROM ap_push_rules WHERE code = %s", (DEFAULT_RULE_CODE,)) or row
        return row
    execute(
        """
        INSERT INTO ap_push_rules
          (code, name, source_code, enabled, push_cron, receive_id_type, recipients_json, template_code, top_n)
        VALUES (%s, %s, %s, 1, %s, 'email', %s, 'daily_summary', 20)
        """,
        (
            DEFAULT_RULE_CODE,
            "日报推送",
            DEFAULT_SOURCE_CODE,
            "30 8 * * *",
            json.dumps(recipients, ensure_ascii=False),
        ),
    )
    return fetchone("SELECT * FROM ap_push_rules WHERE code = %s", (DEFAULT_RULE_CODE,)) or {}


def list_rules() -> list[dict[str, Any]]:
    ensure_default_rule()
    rows = fetchall("SELECT * FROM ap_push_rules ORDER BY id")
    for r in rows:
        r["recipients"] = _as_list_json(r.get("recipients_json"))
    return rows


def update_rule(
    code: str,
    *,
    recipients: list[str] | None = None,
    enabled: bool | None = None,
    push_cron: str | None = None,
    top_n: int | None = None,
    receive_id_type: str | None = None,
    source_code: str | None = None,
    filter_start_date: date | str | None = None,
    filter_end_date: date | str | None = None,
    clear_date_filter: bool = False,
) -> dict[str, Any]:
    rule = fetchone("SELECT * FROM ap_push_rules WHERE code = %s", (code,))
    if not rule:
        raise RuntimeError(f"未知推送规则: {code}")
    if recipients is not None:
        execute(
            "UPDATE ap_push_rules SET recipients_json=%s, updated_at=%s WHERE id=%s",
            (json.dumps(recipients, ensure_ascii=False), _now(), rule["id"]),
        )
    if enabled is not None:
        execute(
            "UPDATE ap_push_rules SET enabled=%s, updated_at=%s WHERE id=%s",
            (1 if enabled else 0, _now(), rule["id"]),
        )
    if push_cron is not None:
        cron = push_cron.strip()
        if len(cron.split()) != 5:
            raise RuntimeError("push_cron 应为 5 段表达式，如 30 8 * * *")
        execute(
            "UPDATE ap_push_rules SET push_cron=%s, updated_at=%s WHERE id=%s",
            (cron, _now(), rule["id"]),
        )
    if top_n is not None:
        n = int(top_n)
        if n < 1 or n > 500:
            raise RuntimeError("top_n 需在 1–500")
        execute(
            "UPDATE ap_push_rules SET top_n=%s, updated_at=%s WHERE id=%s",
            (n, _now(), rule["id"]),
        )
    if receive_id_type is not None:
        rid = receive_id_type.strip()
        if rid not in {"open_id", "user_id", "chat_id", "email"}:
            raise RuntimeError("receive_id_type 仅支持 open_id / user_id / chat_id / email")
        execute(
            "UPDATE ap_push_rules SET receive_id_type=%s, updated_at=%s WHERE id=%s",
            (rid, _now(), rule["id"]),
        )
    if source_code is not None:
        sc = _validate_source_code(source_code)
        src = fetchone("SELECT name FROM da_sources WHERE code = %s", (sc,)) or {}
        name = f"{src.get('name') or sc} · 日推"
        execute(
            "UPDATE ap_push_rules SET source_code=%s, name=%s, updated_at=%s WHERE id=%s",
            (sc, name[:128], _now(), rule["id"]),
        )
    if clear_date_filter:
        execute(
            "UPDATE ap_push_rules SET filter_start_date=NULL, filter_end_date=NULL, updated_at=%s WHERE id=%s",
            (_now(), rule["id"]),
        )
    else:
        touching_dates = filter_start_date is not None or filter_end_date is not None
        if touching_dates:
            if filter_start_date is None:
                start = _to_date(rule.get("filter_start_date"))
            elif filter_start_date == "":
                start = None
            else:
                start = _to_date(filter_start_date)
            if filter_end_date is None:
                end = _to_date(rule.get("filter_end_date"))
            elif filter_end_date == "":
                end = None
            else:
                end = _to_date(filter_end_date)
            if start and end and start > end:
                raise RuntimeError("开始日期不能晚于结束日期")
            execute(
                """
                UPDATE ap_push_rules
                SET filter_start_date=%s, filter_end_date=%s, updated_at=%s
                WHERE id=%s
                """,
                (start, end, _now(), rule["id"]),
            )
    register_push_jobs()
    return fetchone("SELECT * FROM ap_push_rules WHERE code = %s", (code,)) or {}


def _to_float(value: Any) -> float | None:
    if value is None or value == "" or value == "-":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt_num(value: Any, *, kind: str = "money") -> str:
    if value is None or value == "" or value == "-":
        return "-"
    try:
        n = float(value)
    except (TypeError, ValueError):
        return str(value)
    if kind == "money":
        return f"{n:,.2f}"
    if kind == "ratio":
        if abs(n) <= 1.5:
            return f"{n * 100:.2f}%"
        return f"{n:.2f}%"
    if kind == "roi_pct":
        if abs(n) <= 1.5:
            return f"{n * 100:.2f}%"
        return f"{n:.2f}%"
    if kind == "roi":
        return f"{n:.4f}"
    return f"{n:.4f}"


def _roi_pct_number(value: Any) -> float | None:
    n = _to_float(value)
    if n is None:
        return None
    if abs(n) <= 1.5:
        return round(n * 100, 2)
    return round(n, 2)


def build_push_content(
    items: list[dict[str, Any]],
    *,
    top_n: int = 20,
    source_code: str = "",
    source_name: str = "",
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """组装飞书卡片表格（列对齐）+ 预览文本。"""
    name = source_name or source_code or "数据分析"
    title = f"EvaDance · {name}"
    is_116 = "116" in (source_code or "")
    shown = items[:top_n]

    meta_parts = []
    if start or end:
        meta_parts.append(f"区间：**{start or '…'} ~ {end or '…'}**")
    meta_parts.append(f"生成时间：{_now()}")
    meta_parts.append(f"样本行数：{len(items)}（展示前 {min(top_n, len(items))}）")
    meta_md = "\n".join(meta_parts)

    preview_lines = [title, "", *meta_parts, ""]
    rows: list[dict[str, Any]] = []

    if not shown:
        preview_lines.append("（暂无数据，请先在「数据分析」同步，或放宽日期/条数筛选）")
        table_element = {
            "tag": "markdown",
            "content": "（暂无数据，请先在「数据分析」同步，或放宽日期/条数筛选）",
        }
    elif is_116:
        columns = [
            {"name": "optimizer", "display_name": "优化师", "data_type": "text", "width": "100px"},
            {"name": "biz_date", "display_name": "日期", "data_type": "text", "width": "110px"},
            {
                "name": "spend",
                "display_name": "消耗",
                "data_type": "number",
                "width": "100px",
                "horizontal_align": "right",
                "format": {"precision": 2, "separator": True},
            },
            {
                "name": "revenue_d0",
                "display_name": "首日收入",
                "data_type": "number",
                "width": "110px",
                "horizontal_align": "right",
                "format": {"precision": 2, "separator": True},
            },
            {
                "name": "roi0",
                "display_name": "ROI0",
                "data_type": "lark_md",
                "width": "90px",
                "horizontal_align": "right",
            },
            {
                "name": "gp1",
                "display_name": "GP1",
                "data_type": "number",
                "width": "100px",
                "horizontal_align": "right",
                "format": {"precision": 2, "separator": True},
            },
        ]
        for item in shown:
            payload = item.get("payload") or {}
            metrics = item.get("metrics") or {}
            day = str(item.get("business_date") or payload.get("统计周期") or payload.get("日期") or "-")
            opt = str(payload.get("优化师") or "-")
            spend = _to_float(payload.get("消耗") or metrics.get("spend"))
            revenue = _to_float(payload.get("首日收入") or metrics.get("revenue_d0"))
            gp1 = _to_float(payload.get("GP1") or metrics.get("gp1"))
            roi_pct = _roi_pct_number(payload.get("ROI0") or metrics.get("roi0"))
            roi_md = f"**{roi_pct:.2f}%**" if roi_pct is not None else "-"
            rows.append(
                {
                    "optimizer": opt,
                    "biz_date": day,
                    "spend": spend if spend is not None else 0,
                    "revenue_d0": revenue if revenue is not None else 0,
                    "roi0": roi_md,
                    "gp1": gp1 if gp1 is not None else 0,
                }
            )
            preview_lines.append(
                f"优化师: {opt} ; 日期: {day} ; 消耗: {_fmt_num(spend, kind='money')} ; "
                f"首日收入: {_fmt_num(revenue, kind='money')} ; ROI0: {_fmt_num(payload.get('ROI0') or metrics.get('roi0'), kind='roi_pct')} ; "
                f"GP1: {_fmt_num(gp1, kind='money')}"
            )
            preview_lines.append("")
        table_element = {
            "tag": "table",
            "element_id": "push_table",
            "page_size": min(10, max(5, len(rows))),
            "row_height": "middle",
            "header_style": {
                "bold": True,
                "background_style": "grey",
                "text_align": "left",
            },
            "columns": columns,
            "rows": rows,
        }
    else:
        columns = [
            {"name": "biz_date", "display_name": "日期", "data_type": "text", "width": "110px"},
            {
                "name": "spend",
                "display_name": "消耗",
                "data_type": "number",
                "width": "110px",
                "horizontal_align": "right",
                "format": {"precision": 2, "separator": True},
            },
            {
                "name": "revenue_d0",
                "display_name": "首日收入",
                "data_type": "number",
                "width": "110px",
                "horizontal_align": "right",
                "format": {"precision": 2, "separator": True},
            },
            {
                "name": "bonus",
                "display_name": "赠金",
                "data_type": "number",
                "width": "100px",
                "horizontal_align": "right",
                "format": {"precision": 2, "separator": True},
            },
            {
                "name": "bonus_ratio",
                "display_name": "赠金占比",
                "data_type": "lark_md",
                "width": "90px",
                "horizontal_align": "right",
            },
            {
                "name": "roi0",
                "display_name": "ROI0",
                "data_type": "lark_md",
                "width": "90px",
                "horizontal_align": "right",
            },
        ]
        for item in shown:
            payload = item.get("payload") or {}
            metrics = item.get("metrics") or {}
            day = str(item.get("business_date") or payload.get("统计周期") or payload.get("日期") or "-")
            spend = _to_float(payload.get("消耗") or metrics.get("spend"))
            revenue = _to_float(payload.get("首日收入") or metrics.get("revenue_d0"))
            bonus = _to_float(payload.get("赠金消耗") or metrics.get("bonus_spend"))
            ratio_txt = _fmt_num(payload.get("赠金消耗比例") or metrics.get("bonus_spend_ratio"), kind="ratio")
            roi_pct = _roi_pct_number(payload.get("ROI0") or metrics.get("roi0"))
            roi_md = f"**{roi_pct:.2f}%**" if roi_pct is not None else "-"
            rows.append(
                {
                    "biz_date": day,
                    "spend": spend if spend is not None else 0,
                    "revenue_d0": revenue if revenue is not None else 0,
                    "bonus": bonus if bonus is not None else 0,
                    "bonus_ratio": f"**{ratio_txt}**" if ratio_txt != "-" else "-",
                    "roi0": roi_md,
                }
            )
            preview_lines.append(
                f"日期: {day} ; 消耗: {_fmt_num(spend, kind='money')} ; "
                f"首日收入: {_fmt_num(revenue, kind='money')} ; 赠金: {_fmt_num(bonus, kind='money')} ; "
                f"赠金占比: {ratio_txt} ; ROI0: {_fmt_num(payload.get('ROI0') or metrics.get('roi0'), kind='roi_pct')}"
            )
            preview_lines.append("")
        table_element = {
            "tag": "table",
            "element_id": "push_table",
            "page_size": min(10, max(5, len(rows))),
            "row_height": "middle",
            "header_style": {
                "bold": True,
                "background_style": "grey",
                "text_align": "left",
            },
            "columns": columns,
            "rows": rows,
        }

    preview_lines.append("— 由 EvaDance 自动推送")
    card = {
        "schema": "2.0",
        "config": {"update_multi": True, "width_mode": "fill"},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": title[:50]},
        },
        "body": {
            "vertical_spacing": "large",
            "padding": "12px 12px 12px 12px",
            "elements": [
                {"tag": "markdown", "content": meta_md},
                table_element,
                {"tag": "markdown", "content": "— 由 EvaDance 自动推送"},
            ],
        },
    }
    return {
        "title": title,
        "lines": [ln for ln in preview_lines if ln != title],
        "text": "\n".join(preview_lines),
        "card": card,
        "row_count": len(rows),
    }


def format_daily_summary(
    items: list[dict[str, Any]],
    *,
    top_n: int = 20,
    source_code: str = "",
    source_name: str = "",
    start: date | None = None,
    end: date | None = None,
) -> str:
    return build_push_content(
        items,
        top_n=top_n,
        source_code=source_code,
        source_name=source_name,
        start=start,
        end=end,
    )["text"]


def _resolve_query_opts(
    rule: dict[str, Any],
    *,
    source_code: str | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    top_n: int | None = None,
) -> dict[str, Any]:
    sc = _validate_source_code(source_code or str(rule.get("source_code") or DEFAULT_SOURCE_CODE))
    src = fetchone("SELECT * FROM da_sources WHERE code = %s", (sc,)) or {}
    limit = int(top_n if top_n is not None else (rule.get("top_n") or 20))
    limit = max(1, min(500, limit))
    if start_date is not None:
        start = _to_date(start_date) if start_date != "" else None
    else:
        start = _to_date(rule.get("filter_start_date"))
    if end_date is not None:
        end = _to_date(end_date) if end_date != "" else None
    else:
        end = _to_date(rule.get("filter_end_date"))
    if start and end and start > end:
        raise RuntimeError("开始日期不能晚于结束日期")
    return {
        "source_code": sc,
        "source_name": src.get("name") or sc,
        "start": start,
        "end": end,
        "top_n": limit,
    }


def _normalize_recipients(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = value.replace(";", ",").replace("\n", ",").split(",")
        return [p.strip() for p in parts if p.strip()]
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            text = str(item or "").strip()
            if text:
                out.append(text)
        return out
    return []


def _normalize_receive_id_type(value: Any, fallback: str = "email") -> str:
    rid = str(value or fallback).strip() or fallback
    if rid not in {"open_id", "user_id", "chat_id", "email"}:
        raise RuntimeError("receive_id_type 仅支持 open_id / user_id / chat_id / email")
    return rid


def preview_message(
    rule_code: str = DEFAULT_RULE_CODE,
    *,
    source_code: str | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    top_n: int | None = None,
    recipients: list[str] | None = None,
    receive_id_type: str | None = None,
) -> dict[str, Any]:
    rule = (
        ensure_default_rule()
        if rule_code == DEFAULT_RULE_CODE
        else fetchone("SELECT * FROM ap_push_rules WHERE code = %s", (rule_code,))
    )
    if not rule:
        raise RuntimeError(f"未知推送规则: {rule_code}")
    opts = _resolve_query_opts(
        rule,
        source_code=source_code,
        start_date=start_date,
        end_date=end_date,
        top_n=top_n,
    )
    preview = query_preview(
        opts["source_code"],
        limit=opts["top_n"],
        start=opts["start"],
        end=opts["end"],
    )
    content = build_push_content(
        preview.get("items") or [],
        top_n=opts["top_n"],
        source_code=opts["source_code"],
        source_name=str(opts["source_name"]),
        start=opts["start"],
        end=opts["end"],
    )
    text = content["text"]
    if recipients is not None:
        resolved_recipients = _normalize_recipients(recipients)
    else:
        resolved_recipients = _normalize_recipients(_as_list_json(rule.get("recipients_json")))
        if not resolved_recipients:
            env_raw = (os.getenv("AUTO_PUSH_RECIPIENTS") or "").strip()
            if env_raw:
                resolved_recipients = _normalize_recipients(env_raw)
    rid_type = _normalize_receive_id_type(
        receive_id_type if receive_id_type is not None else rule.get("receive_id_type"),
        fallback="email",
    )
    return {
        "ok": True,
        "rule_code": rule["code"],
        "recipients": resolved_recipients,
        "receive_id_type": rid_type,
        "message": text,
        "title": content["title"],
        "lines": content["lines"],
        "card": content.get("card"),
        "source": preview.get("source"),
        "source_code": opts["source_code"],
        "filters": {
            "start": opts["start"].isoformat() if opts["start"] else None,
            "end": opts["end"].isoformat() if opts["end"] else None,
            "top_n": opts["top_n"],
        },
        "row_count": preview.get("count") or 0,
    }


def run_push(
    rule_code: str = DEFAULT_RULE_CODE,
    *,
    dry_run: bool = False,
    source_code: str | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    top_n: int | None = None,
    recipients: list[str] | None = None,
    receive_id_type: str | None = None,
) -> dict[str, Any]:
    rule = fetchone("SELECT * FROM ap_push_rules WHERE code = %s", (rule_code,)) or ensure_default_rule()
    if not rule.get("enabled") and not dry_run:
        return {"ok": False, "summary": "推送规则已禁用", "status": "disabled"}

    run_id = execute(
        "INSERT INTO ap_push_runs (rule_id, started_at, status) VALUES (%s, %s, 'running')",
        (rule["id"], _now()),
    )
    preview = preview_message(
        rule["code"],
        source_code=source_code,
        start_date=start_date,
        end_date=end_date,
        top_n=top_n,
        recipients=recipients,
        receive_id_type=receive_id_type,
    )
    text = preview["message"]
    title = preview.get("title") or "EvaDance 数据推送"
    card = preview.get("card")
    recipients = preview["recipients"]
    receive_id_type = preview["receive_id_type"]

    if dry_run:
        execute(
            """
            UPDATE ap_push_runs
            SET finished_at=%s, status='dry_run', recipient_count=%s, message_preview=%s, detail_json=%s
            WHERE id=%s
            """,
            (
                _now(),
                len(recipients),
                text[:2000],
                json.dumps(
                    {
                        "dry_run": True,
                        "filters": preview.get("filters"),
                        "receive_id_type": receive_id_type,
                        "recipients": recipients,
                    },
                    ensure_ascii=False,
                ),
                run_id,
            ),
        )
        return {
            "ok": True,
            "status": "dry_run",
            "summary": f"预览成功，将推送给 {len(recipients)} 人（未实际发送）",
            "message": text,
            "recipients": recipients,
            "row_count": preview.get("row_count"),
            "filters": preview.get("filters"),
        }

    if not recipients:
        execute(
            """
            UPDATE ap_push_runs
            SET finished_at=%s, status='failed', message_preview=%s, detail_json=%s
            WHERE id=%s
            """,
            (
                _now(),
                text[:500],
                json.dumps({"error": "no recipients", "receive_id_type": receive_id_type}, ensure_ascii=False),
                run_id,
            ),
        )
        return {
            "ok": False,
            "status": "failed",
            "summary": "未配置接收人。请在页面填写邮箱（或 open_id）后先保存，或直接推送时带上接收人。",
            "message": text,
        }

    from backend.integrations.feishu_scraper.client import FeishuClient

    app_id, app_secret = _feishu_creds()
    client = FeishuClient(app_id, app_secret)
    results = []
    errors = []
    for rid in recipients:
        try:
            if card:
                data = client.send_interactive_card(
                    rid,
                    card,
                    receive_id_type=receive_id_type,
                )
            else:
                data = client.send_post_message(
                    rid,
                    title,
                    preview.get("lines") or [text],
                    receive_id_type=receive_id_type,
                )
            results.append({"receive_id": rid, "ok": True, "message_id": (data or {}).get("message_id")})
        except Exception as exc:  # noqa: BLE001
            logger.exception("push failed to %s", rid)
            errors.append({"receive_id": rid, "ok": False, "error": str(exc)})

    status = "success" if not errors else ("partial" if results else "failed")
    execute(
        """
        UPDATE ap_push_runs
        SET finished_at=%s, status=%s, recipient_count=%s, message_preview=%s, detail_json=%s
        WHERE id=%s
        """,
        (
            _now(),
            status,
            len(recipients),
            text[:2000],
            json.dumps(
                {
                    "sent": results,
                    "errors": errors,
                    "filters": preview.get("filters"),
                    "receive_id_type": receive_id_type,
                },
                ensure_ascii=False,
            ),
            run_id,
        ),
    )
    execute(
        "UPDATE ap_push_rules SET last_push_at=%s, last_status=%s, updated_at=%s WHERE id=%s",
        (_now(), status, _now(), rule["id"]),
    )
    return {
        "ok": status in ("success", "partial"),
        "status": status,
        "summary": f"推送完成：成功 {len(results)} / 失败 {len(errors)}",
        "sent": results,
        "errors": errors,
        "message": text,
        "row_count": preview.get("row_count"),
        "filters": preview.get("filters"),
    }


def list_push_runs(limit: int = 20) -> list[dict[str, Any]]:
    ensure_default_rule()
    rows = fetchall("SELECT * FROM ap_push_runs ORDER BY id DESC LIMIT %s", (limit,))
    for row in rows:
        detail = row.get("detail_json")
        parsed: dict[str, Any] = {}
        if isinstance(detail, dict):
            parsed = detail
        elif isinstance(detail, str) and detail.strip():
            try:
                parsed = json.loads(detail)
            except Exception:  # noqa: BLE001
                parsed = {}
        row["detail"] = parsed
        err = parsed.get("error")
        errs = parsed.get("errors") or []
        if err:
            row["error_summary"] = str(err)
        elif errs:
            first = errs[0] if isinstance(errs, list) and errs else {}
            row["error_summary"] = str((first or {}).get("error") or errs)
        else:
            row["error_summary"] = None
    return rows


def register_push_jobs() -> None:
    for rule in list_rules():
        if not rule.get("enabled"):
            continue
        code = rule["code"]
        cron = rule.get("push_cron") or "30 8 * * *"

        def _job(rule_code: str = code) -> None:
            run_push(rule_code, dry_run=False)

        upsert_cron_job(f"ap_push_{code}", _job, cron)


def available_sources() -> list[dict[str, Any]]:
    ensure_default_source()
    out = []
    for s in list_sources():
        code = str(s.get("code") or "")
        if code not in ALLOWED_FACT_TABLES:
            continue
        out.append(
            {
                "code": code,
                "name": s.get("name"),
                "fact_table": s.get("fact_table"),
                "dashboard_id": s.get("dashboard_id"),
                "last_row_count": s.get("last_row_count"),
                "last_status": s.get("last_status"),
            }
        )
    return out
