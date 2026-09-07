"""自动推送：读取数据分析结果 → 格式化 → 飞书 IM。"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from typing import Any

from backend.db import ensure_schema, execute, fetchall, fetchone
from backend.plugins.tools_data_analysis.service import (
    DEFAULT_SOURCE_CODE,
    ensure_default_source,
    list_sources,
    query_preview,
)
from backend.services.job_scheduler import get_scheduler, remove_job, upsert_cron_job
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

DEFAULT_RULE_CODE = "daily_drama_summary"
# top_n=0 表示「全部推送」；实际拉取上限（飞书卡片不宜无限行）
ALL_PUSH_LIMIT = 2000


def _normalize_top_n(value: Any, *, default: int = 20) -> tuple[int, bool]:
    """返回 (查询 limit, 是否全部推送)。规则库中 0 = 全部。"""
    if value is None or value == "":
        return max(1, min(500, int(default))), False
    n = int(value)
    if n == 0:
        return ALL_PUSH_LIMIT, True
    return max(1, min(500, n)), False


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


def ensure_ap_settings() -> dict[str, Any]:
    ensure_schema()
    row = fetchone("SELECT * FROM ap_settings WHERE id = 1")
    if row:
        return row
    app_id = env_first("AUTO_PUSH_FEISHU_APP_ID", "FEISHU_APP_ID")
    app_secret = env_first("AUTO_PUSH_FEISHU_APP_SECRET", "FEISHU_APP_SECRET")
    recipients = []
    raw = env_first("AUTO_PUSH_RECIPIENTS")
    if raw:
        recipients = [x.strip() for x in raw.replace(";", ",").split(",") if x.strip()]
    receive_type = env_first("AUTO_PUSH_RECEIVE_ID_TYPE") or "email"
    execute(
        """
        INSERT INTO ap_settings
          (id, feishu_app_id, feishu_app_secret, default_receive_id_type, default_recipients_json, updated_at)
        VALUES (1, %s, %s, %s, %s, %s)
        """,
        (app_id, app_secret, receive_type, json.dumps(recipients, ensure_ascii=False), _now()),
    )
    return fetchone("SELECT * FROM ap_settings WHERE id = 1") or {
        "id": 1,
        "feishu_app_id": app_id,
        "feishu_app_secret": app_secret,
        "default_receive_id_type": receive_type,
        "default_recipients_json": json.dumps(recipients, ensure_ascii=False),
    }


def get_ap_settings_public() -> dict[str, Any]:
    row = ensure_ap_settings()
    secret_info = public_secret_fields(row.get("feishu_app_secret"))
    recipients = _as_list_json(row.get("default_recipients_json"))
    return {
        "feishu_app_id": row.get("feishu_app_id") or "",
        "feishu_app_secret_masked": secret_info["masked"] or SECRET_PLACEHOLDER,
        "has_feishu_secret": bool(secret_info["has_secret"]),
        "default_receive_id_type": (row.get("default_receive_id_type") or "email").strip() or "email",
        "default_recipients": recipients,
        "updated_at": str(row.get("updated_at") or "") or None,
    }


def update_ap_settings(
    *,
    feishu_app_id: str | None = None,
    feishu_app_secret: str | None = None,
    default_receive_id_type: str | None = None,
    default_recipients: list[str] | None = None,
) -> dict[str, Any]:
    row = ensure_ap_settings()
    app_id = (
        feishu_app_id.strip()
        if feishu_app_id is not None
        else (row.get("feishu_app_id") or "")
    )
    app_secret = pick_secret(
        feishu_app_secret,
        row.get("feishu_app_secret"),
        "AUTO_PUSH_FEISHU_APP_SECRET",
        "FEISHU_APP_SECRET",
    )
    if feishu_app_id is not None and not app_id:
        app_id = ""
    receive_type = (
        default_receive_id_type.strip()
        if default_receive_id_type is not None
        else (row.get("default_receive_id_type") or "email")
    ) or "email"
    if default_recipients is not None:
        recipients = _normalize_recipients(default_recipients)
    else:
        recipients = _as_list_json(row.get("default_recipients_json"))
    execute(
        """
        UPDATE ap_settings
        SET feishu_app_id=%s, feishu_app_secret=%s,
            default_receive_id_type=%s, default_recipients_json=%s, updated_at=%s
        WHERE id=1
        """,
        (
            app_id.strip(),
            app_secret,
            receive_type,
            json.dumps(recipients, ensure_ascii=False),
            _now(),
        ),
    )
    return get_ap_settings_public()

def _feishu_creds() -> tuple[str, str]:
    row = ensure_ap_settings()
    app_id = resolve_cred(row.get("feishu_app_id"), "AUTO_PUSH_FEISHU_APP_ID", "FEISHU_APP_ID")
    app_secret = resolve_cred(
        row.get("feishu_app_secret"),
        "AUTO_PUSH_FEISHU_APP_SECRET",
        "FEISHU_APP_SECRET",
    )
    if not app_id or not app_secret:
        raise RuntimeError(
            "缺少飞书凭证：请在自动推送页配置 APP_ID/SECRET，或设置 AUTO_PUSH_FEISHU_* / FEISHU_*"
        )
    return app_id, app_secret


def _persist_push_artifact(
    *,
    run_id: int,
    status: str,
    text: str,
    title: str,
    card: dict[str, Any] | None,
    result: dict[str, Any],
) -> str | None:
    try:
        day = datetime.now().strftime("%Y-%m-%d")
        folder = module_data_dir("automation", "auto-push", day, f"run_{run_id}")
        write_text(folder / "message.md", text or "")
        write_json(
            folder / "payload.json",
            {"title": title, "card": card, "message": text},
        )
        write_json(folder / "result.json", {"status": status, **result})
        return str(folder)
    except Exception:  # noqa: BLE001
        logger.exception("failed to persist auto-push artifact run_id=%s", run_id)
        return None


def _validate_source_code(source_code: str) -> str:
    code = (source_code or "").strip()
    if not code:
        raise RuntimeError("数据源不能为空")
    row = fetchone("SELECT code, fact_table FROM da_sources WHERE code = %s", (code,))
    if not row:
        raise RuntimeError(f"数据源不存在: {code}")
    return code


def ensure_default_rule() -> dict[str, Any]:
    ensure_schema()
    ensure_default_source()
    ensure_ap_settings()
    row = fetchone("SELECT * FROM ap_push_rules WHERE code = %s", (DEFAULT_RULE_CODE,))
    recipients = []
    raw = (os.getenv("AUTO_PUSH_RECIPIENTS") or "").strip()
    if raw:
        recipients = [x.strip() for x in raw.replace(";", ",").split(",") if x.strip()]
    if row:
        # 旧规则若绑了已删除/非法源，回落到默认源
        sc = str(row.get("source_code") or "")
        if sc and not fetchone("SELECT id FROM da_sources WHERE code = %s", (sc,)):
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
        # 0 = 全部推送；1–500 = Top N
        if n != 0 and (n < 1 or n > 500):
            raise RuntimeError("top_n 需为 0（全部推送）或 1–500")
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
    push_all: bool = False,
    source_code: str = "",
    source_name: str = "",
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """组装飞书卡片表格（列对齐）+ 预览文本。"""
    name = source_name or source_code or "数据分析"
    title = f"EvaDance · {name}"
    is_116 = "116" in (source_code or "")
    limit = len(items) if push_all else max(1, int(top_n or 20))
    shown = items[:limit]

    meta_parts = []
    if start or end:
        meta_parts.append(f"区间：**{start or '…'} ~ {end or '…'}**")
    meta_parts.append(f"生成时间：{_now()}")
    if push_all:
        meta_parts.append(f"样本行数：{len(shown)}（全部推送）")
    else:
        meta_parts.append(f"样本行数：{len(items)}（展示前 {min(limit, len(items))}）")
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
    push_all: bool = False,
    source_code: str = "",
    source_name: str = "",
    start: date | None = None,
    end: date | None = None,
) -> str:
    return build_push_content(
        items,
        top_n=top_n,
        push_all=push_all,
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
    raw_top = top_n if top_n is not None else rule.get("top_n")
    limit, push_all = _normalize_top_n(raw_top, default=20)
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
        "push_all": push_all,
        "top_n_stored": 0 if push_all else limit,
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
        push_all=bool(opts.get("push_all")),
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
            "top_n": opts.get("top_n_stored", opts["top_n"]),
            "push_all": bool(opts.get("push_all")),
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
    from_schedule: bool = False,
) -> dict[str, Any]:
    rule = fetchone("SELECT * FROM ap_push_rules WHERE code = %s", (rule_code,)) or ensure_default_rule()
    # 定时任务受 enabled 约束；手动推送 / 试跑不受「启用定时」影响
    if from_schedule and not rule.get("enabled") and not dry_run:
        return {"ok": False, "summary": "定时推送已关闭，跳过本次调度", "status": "disabled"}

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
        detail = {
            "dry_run": True,
            "filters": preview.get("filters"),
            "receive_id_type": receive_id_type,
            "recipients": recipients,
        }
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
                json.dumps(detail, ensure_ascii=False),
                run_id,
            ),
        )
        artifact = _persist_push_artifact(
            run_id=run_id,
            status="dry_run",
            text=text,
            title=title,
            card=card,
            result=detail,
        )
        return {
            "ok": True,
            "status": "dry_run",
            "summary": f"预览成功，将推送给 {len(recipients)} 人（未实际发送）",
            "message": text,
            "recipients": recipients,
            "row_count": preview.get("row_count"),
            "filters": preview.get("filters"),
            "artifact_dir": artifact,
        }

    if not recipients:
        detail = {"error": "no recipients", "receive_id_type": receive_id_type}
        execute(
            """
            UPDATE ap_push_runs
            SET finished_at=%s, status='failed', message_preview=%s, detail_json=%s
            WHERE id=%s
            """,
            (
                _now(),
                text[:500],
                json.dumps(detail, ensure_ascii=False),
                run_id,
            ),
        )
        artifact = _persist_push_artifact(
            run_id=run_id,
            status="failed",
            text=text,
            title=title,
            card=card,
            result=detail,
        )
        return {
            "ok": False,
            "status": "failed",
            "summary": "未配置接收人。请在页面填写邮箱（或 open_id）后先保存，或直接推送时带上接收人。",
            "message": text,
            "artifact_dir": artifact,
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
    detail = {
        "sent": results,
        "errors": errors,
        "filters": preview.get("filters"),
        "receive_id_type": receive_id_type,
    }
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
            json.dumps(detail, ensure_ascii=False),
            run_id,
        ),
    )
    execute(
        "UPDATE ap_push_rules SET last_push_at=%s, last_status=%s, updated_at=%s WHERE id=%s",
        (_now(), status, _now(), rule["id"]),
    )
    artifact = _persist_push_artifact(
        run_id=run_id,
        status=status,
        text=text,
        title=title,
        card=card,
        result=detail,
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
        "artifact_dir": artifact,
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


def schedule_status(rule_code: str = DEFAULT_RULE_CODE) -> dict[str, Any]:
    """当前规则的定时注册状态（下次执行时间）。"""
    rule = fetchone("SELECT * FROM ap_push_rules WHERE code = %s", (rule_code,)) or ensure_default_rule()
    code = str(rule.get("code") or rule_code)
    job_id = f"ap_push_{code}"
    next_run = None
    registered = False
    try:
        job = get_scheduler().get_job(job_id)
        if job is not None:
            registered = True
            nrt = getattr(job, "next_run_time", None)
            if nrt is not None:
                next_run = nrt.isoformat()
    except Exception:  # noqa: BLE001
        logger.exception("read schedule status failed job=%s", job_id)
    return {
        "job_id": job_id,
        "enabled": bool(rule.get("enabled")),
        "cron": rule.get("push_cron") or "30 8 * * *",
        "registered": registered and bool(rule.get("enabled")),
        "next_run_at": next_run if rule.get("enabled") else None,
        "timezone": "Asia/Shanghai",
    }


def register_push_jobs() -> None:
    """按库内规则同步 APScheduler：启用则 upsert，关闭则移除。"""
    for rule in list_rules():
        code = str(rule.get("code") or "")
        if not code:
            continue
        job_id = f"ap_push_{code}"
        if not rule.get("enabled"):
            remove_job(job_id)
            continue
        cron = rule.get("push_cron") or "30 8 * * *"

        def _make_job(rule_code: str):
            def _job() -> None:
                try:
                    run_push(rule_code, dry_run=False, from_schedule=True)
                except Exception:  # noqa: BLE001
                    logger.exception("scheduled auto-push failed rule=%s", rule_code)

            return _job

        upsert_cron_job(job_id, _make_job(code), cron)


def available_sources() -> list[dict[str, Any]]:
    ensure_default_source()
    out = []
    for s in list_sources():
        code = str(s.get("code") or "")
        if not code:
            continue
        out.append(
            {
                "code": code,
                "name": s.get("name"),
                "fact_table": s.get("fact_table"),
                "dashboard_id": s.get("dashboard_id"),
                "dashboard_url": s.get("dashboard_url") or "",
                "sync_cron": s.get("sync_cron") or "",
                "enabled": bool(s.get("enabled", 1)),
                "last_row_count": s.get("last_row_count"),
                "last_status": s.get("last_status"),
                "last_sync_at": str(s.get("last_sync_at") or "") or None,
            }
        )
    return out
