"""数据分析：Satori BI → MySQL（按仪表盘字段落表）。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from backend.db import ensure_schema, execute, fetchall, fetchone, ping
from backend.paths import CONFIG_PATH
from backend.services.job_scheduler import remove_job, upsert_cron_job

logger = logging.getLogger(__name__)

DEFAULT_SOURCE_CODE = "satori_dash_135"
DEFAULT_DASHBOARD_ID = 135
DEFAULT_DASHBOARD_GROUP_ID = 11
# 默认源对应的手工事实表（一源一表；禁止运行时自动建表）
DEFAULT_FACT_TABLE = "bi_satori_dash_135"
ALLOWED_FACT_TABLES = {
    "satori_dash_116": "bi_satori_dash_116",
    "satori_dash_135": "bi_satori_dash_135",
}

# 各事实表可写入的业务列（不含 source_id / sync_run_id / row_hash / extra_json / scraped_at）
FACT_DATA_COLUMNS: dict[str, tuple[str, ...]] = {
    "bi_satori_dash_116": (
        "stat_date",
        "is_total_row",
        "optimizer",
        "spend",
        "revenue_d0",
        "roi0",
        "gp1",
    ),
    "bi_satori_dash_135": (
        "stat_date",
        "is_total_row",
        "rn",
        "overview",
        "spend",
        "revenue_d0",
        "conversions",
        "cash_spend",
        "bonus_spend",
        "diff_amount",
        "bonus_spend_ratio",
        "subsidy_amount",
        "roi0",
        "cash_spend_roi0",
    ),
}

DEFAULT_DASHBOARD_URL = (
    "https://satori-bi.shortswave.com/dashboard_group/11/135"
    "?p_DateRange=d_last_14_days_exclude_today"
    "&p_appcode=%5B%22A1177%22%2C%22A1181%22%2C%22A1182%22%5D"
    "&p_copyright=%5B%22ALL%22%5D"
    "&p_country=%5B%22ALL%22%5D"
    "&p_cycle=%E5%A4%A9"
    "&p_drama_id=%5B%22ALL%22%5D"
    "&p_sid=%5B%22ALL%22%5D"
    "&p_%E4%B8%AD%E6%96%87%E5%90%8D=%5B%22ALL%22%5D"
    "&p_%E5%88%86%E7%BB%84%E4%BE%9D%E6%8D%AE=%5B%22%E6%80%BB%E8%A7%88%22%5D"
    "&p_%E7%B2%BE%E5%93%81%E5%89%A7=%5B%22IAP%E7%B2%BE%E5%93%81%E5%89%A7%22%2C%22%E9%9D%9E%E7%B2%BE%E5%93%81%E5%89%A7%22%5D"
)

# BI 表头 → MySQL 列（116/135 共用别名；落表时按 FACT_DATA_COLUMNS 取列）
BI_COLUMN_MAP: dict[str, tuple[str, ...]] = {
    "stat_date": ("统计周期", "日期", "统计日期", "date", "dt", "day"),
    "rn": ("rn", "RN", "排序"),
    "overview": ("总览", "分组依据", "overview"),
    "optimizer": ("优化师", "optimizer", "投手", "负责人"),
    "spend": ("消耗", "花费", "cost", "spend"),
    "revenue_d0": ("首日收入", "当日收入", "d0收入", "first_day_revenue"),
    "conversions": ("转化量", "转化", "conversions"),
    "cash_spend": ("现金消耗", "cash_spend"),
    "bonus_spend": ("赠金消耗", "bonus_spend"),
    "diff_amount": ("差异", "diff", "difference"),
    "bonus_spend_ratio": ("赠金消耗比例", "bonus_ratio"),
    "subsidy_amount": ("应补贴金额", "补贴", "subsidy"),
    "roi0": ("ROI0", "ROI", "roi0", "d0_roi"),
    "cash_spend_roi0": ("现金消耗ROI0", "现金消耗ROI", "cash_roi0"),
    "gp1": ("GP1", "gp1", "GP_1"),
}

_DECIMAL_FIELDS = {
    "spend",
    "revenue_d0",
    "conversions",
    "cash_spend",
    "bonus_spend",
    "diff_amount",
    "bonus_spend_ratio",
    "subsidy_amount",
    "roi0",
    "cash_spend_roi0",
    "gp1",
}

_PAYLOAD_LABELS: dict[str, str] = {
    "overview": "总览",
    "rn": "rn",
    "optimizer": "优化师",
    "spend": "消耗",
    "revenue_d0": "首日收入",
    "conversions": "转化量",
    "cash_spend": "现金消耗",
    "bonus_spend": "赠金消耗",
    "diff_amount": "差异",
    "bonus_spend_ratio": "赠金消耗比例",
    "subsidy_amount": "应补贴金额",
    "roi0": "ROI0",
    "cash_spend_roi0": "现金消耗ROI0",
    "gp1": "GP1",
}


def resolve_fact_table(src: dict[str, Any]) -> str:
    """返回数据源绑定的手工事实表；不在白名单则拒绝（避免动态建表）。"""
    code = str(src.get("code") or "")
    expected = ALLOWED_FACT_TABLES.get(code)
    configured = (src.get("fact_table") or "").strip()
    table = configured or expected or ""
    if not table or table not in ALLOWED_FACT_TABLES.values():
        raise RuntimeError(
            f"数据源 {code or '?'} 未配置合法 fact_table。"
            f"请在 database/004 中手工建表并写入 da_sources.fact_table。"
        )
    if expected and table != expected:
        raise RuntimeError(f"数据源 {code} 的 fact_table 应为 {expected}，当前为 {table}")
    return table


def _ident_ok(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name or ""))


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _env_dashboard_url() -> str:
    try:
        from project_env import load_dotenv

        load_dotenv()
    except Exception:  # noqa: BLE001
        pass
    return (os.getenv("DATA_ANALYSIS_DASHBOARD_URL") or "").strip() or DEFAULT_DASHBOARD_URL


def _norm_header(name: str) -> str:
    return re.sub(r"\s+", "", str(name)).lower()


def _build_header_index(columns: list[str]) -> dict[str, str]:
    """normalized header -> original header"""
    return {_norm_header(c): c for c in columns}


def _pick(row: dict[str, Any], header_index: dict[str, str], aliases: tuple[str, ...]) -> Any:
    for alias in aliases:
        key = header_index.get(_norm_header(alias))
        if key is not None and row.get(key) is not None and str(row.get(key)).strip() != "":
            return row.get(key)
    return None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    text = str(value).strip().replace(",", "")
    if not text or text.lower() in {"nan", "none", "null", "-"}:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _to_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    text = str(value).strip()
    if not text or text.lower() in {"total", "合计", "汇总", "nan"}:
        return None
    text = text[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _to_str(value: Any, limit: int = 255) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    return text[:limit]


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(Decimal(str(value).strip().replace(",", "")))
    except (InvalidOperation, ValueError, TypeError):
        return None


def map_bi_row(raw: dict[str, Any], columns: list[str]) -> dict[str, Any]:
    header_index = _build_header_index(columns)
    mapped: dict[str, Any] = {}
    used_headers: set[str] = set()
    for field, aliases in BI_COLUMN_MAP.items():
        val = _pick(raw, header_index, aliases)
        if val is None:
            mapped[field] = None
            continue
        for alias in aliases:
            h = header_index.get(_norm_header(alias))
            if h is not None:
                used_headers.add(h)
                break
        if field == "stat_date":
            mapped[field] = _to_date(val)
        elif field == "rn":
            mapped[field] = _to_int(val)
        elif field in _DECIMAL_FIELDS:
            mapped[field] = _to_decimal(val)
        else:
            mapped[field] = _to_str(val)

    date_raw = _pick(raw, header_index, BI_COLUMN_MAP["stat_date"])
    opt_raw = mapped.get("optimizer")
    is_total = False
    if date_raw is not None and str(date_raw).strip().lower() in {"total", "合计", "汇总"}:
        is_total = True
        mapped["stat_date"] = None
    if opt_raw is not None and str(opt_raw).strip().lower() in {"total", "合计", "汇总", "全部"}:
        is_total = True
    mapped["is_total_row"] = 1 if is_total else 0

    extras: dict[str, Any] = {}
    for col in columns:
        if col in used_headers:
            continue
        v = raw.get(col)
        if v is None or str(v).strip() == "" or str(v).lower() == "nan":
            continue
        if hasattr(v, "isoformat"):
            extras[col] = v.isoformat()
        else:
            try:
                json.dumps(v)
                extras[col] = v
            except TypeError:
                extras[col] = str(v)
    mapped["extra_json"] = extras or None
    return mapped


def _row_hash(mapped: dict[str, Any]) -> str:
    payload = {
        k: (
            str(v)
            if isinstance(v, (Decimal, date, datetime))
            else v
        )
        for k, v in mapped.items()
        if k != "extra_json"
    }
    if mapped.get("extra_json"):
        payload["extra_json"] = mapped["extra_json"]
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def ensure_default_source() -> dict[str, Any]:
    """确保手工数据源存在，并返回默认源（135）。"""
    ensure_schema()
    url_135 = _env_dashboard_url()
    url_116 = (
        "https://satori-bi.shortswave.com/dashboard_group/11/116"
        "?p_appcode=%5B%22A1177%22%2C%22A1181%22%2C%22A1182%22%5D"
        "&p_copyright=%5B%22ALL%22%5D"
        "&p_cycle=%E5%A4%A9"
        "&p_daterange=d_last_14_days_exclude_today"
    )
    specs = [
        {
            "code": "satori_dash_116",
            "name": "优化师投放数据_minis",
            "dashboard_id": 116,
            "dashboard_group_id": 11,
            "dashboard_url": url_116,
            "fact_table": "bi_satori_dash_116",
        },
        {
            "code": "satori_dash_135",
            "name": "赠金和消耗数据_minis",
            "dashboard_id": 135,
            "dashboard_group_id": 11,
            "dashboard_url": url_135,
            "fact_table": "bi_satori_dash_135",
        },
    ]
    for spec in specs:
        row = fetchone("SELECT * FROM da_sources WHERE code = %s", (spec["code"],))
        if row:
            patches: list[str] = []
            vals: list[Any] = []
            if not (row.get("fact_table") or "").strip():
                patches.append("fact_table=%s")
                vals.append(spec["fact_table"])
            if spec["code"] == "satori_dash_116" and "p_cycle=%E7%B4%AF%E8%AE%A1" in str(
                row.get("dashboard_url") or ""
            ):
                patches.extend(["dashboard_url=%s", "name=%s"])
                vals.extend([spec["dashboard_url"], spec["name"]])
            if patches:
                vals.append(spec["code"])
                execute(
                    f"UPDATE da_sources SET {', '.join(patches)} WHERE code=%s",
                    tuple(vals),
                )
            continue
        execute(
            """
            INSERT INTO da_sources
              (code, name, dashboard_id, dashboard_group_id, dashboard_url, fact_table, enabled, sync_cron)
            VALUES (%s, %s, %s, %s, %s, %s, 1, %s)
            """,
            (
                spec["code"],
                spec["name"],
                spec["dashboard_id"],
                spec["dashboard_group_id"],
                spec["dashboard_url"],
                spec["fact_table"],
                "0 8 * * *",
            ),
        )
    # 无权限看板不再维护
    orphan = fetchone("SELECT id FROM da_sources WHERE code = %s", ("satori_dash_117",))
    if orphan:
        execute("DELETE FROM da_sources WHERE code = %s", ("satori_dash_117",))
    return fetchone("SELECT * FROM da_sources WHERE code = %s", (DEFAULT_SOURCE_CODE,)) or {}


def list_sources() -> list[dict[str, Any]]:
    ensure_default_source()
    return fetchall("SELECT * FROM da_sources ORDER BY id")


def get_source(source_code: str) -> dict[str, Any]:
    ensure_default_source()
    row = fetchone("SELECT * FROM da_sources WHERE code = %s", (source_code,))
    if not row:
        raise RuntimeError(f"未知数据源: {source_code}")
    return row


def _expected_dashboard_id(code: str) -> int | None:
    m = re.fullmatch(r"satori_dash_(\d+)", code or "")
    return int(m.group(1)) if m else None


def update_source(
    source_code: str,
    *,
    name: str | None = None,
    dashboard_url: str | None = None,
    sync_cron: str | None = None,
    enabled: bool | None = None,
) -> dict[str, Any]:
    """修改数据源可编辑字段；code / fact_table 不可改（一源一表手工绑定）。"""
    src = get_source(source_code)
    fields: dict[str, Any] = {}

    if name is not None:
        n = name.strip()
        if not n:
            raise RuntimeError("名称不能为空")
        if len(n) > 128:
            raise RuntimeError("名称过长")
        fields["name"] = n

    if dashboard_url is not None:
        url = dashboard_url.strip()
        if not url:
            raise RuntimeError("dashboard_url 不能为空")
        from backend.integrations.satori_scraper.url_parser import parse_dashboard_url

        try:
            parsed = parse_dashboard_url(url)
        except ValueError as exc:
            raise RuntimeError(f"无效的仪表盘 URL：{exc}") from exc
        expected_id = _expected_dashboard_id(source_code)
        if expected_id is not None and int(parsed["dashboard_id"]) != expected_id:
            raise RuntimeError(
                f"数据源 {source_code} 绑定看板 {expected_id}，"
                f"URL 中的 dashboard_id={parsed['dashboard_id']} 不一致"
            )
        fields["dashboard_url"] = url
        fields["dashboard_id"] = int(parsed["dashboard_id"])
        fields["dashboard_group_id"] = int(parsed["group_id"])

    if sync_cron is not None:
        cron = sync_cron.strip()
        parts = cron.split()
        if len(parts) != 5:
            raise RuntimeError("sync_cron 应为 5 段表达式，如 0 8 * * *")
        fields["sync_cron"] = cron

    if enabled is not None:
        fields["enabled"] = 1 if enabled else 0

    if not fields:
        return src

    sets = ", ".join(f"{k}=%s" for k in fields)
    params = list(fields.values()) + [_now(), source_code]
    execute(
        f"UPDATE da_sources SET {sets}, updated_at=%s WHERE code=%s",
        tuple(params),
    )
    try:
        register_sync_jobs()
    except Exception:  # noqa: BLE001
        logger.exception("re-register sync jobs after source update failed")
    return get_source(source_code)


def list_sync_runs(source_code: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
    ensure_default_source()
    if source_code:
        src = fetchone("SELECT id FROM da_sources WHERE code = %s", (source_code,))
        if not src:
            return []
        return fetchall(
            "SELECT * FROM da_sync_runs WHERE source_id = %s ORDER BY id DESC LIMIT %s",
            (src["id"], limit),
        )
    return fetchall("SELECT * FROM da_sync_runs ORDER BY id DESC LIMIT %s", (limit,))


def _scrape_dataframe(*, dashboard_url: str, start: date | None = None, end: date | None = None) -> Any:
    from backend.integrations.satori_scraper.config_manager import run_scrape_with_filters

    if end is None:
        end = date.today() - timedelta(days=1)
    if start is None:
        start = end - timedelta(days=13)
    # 只覆盖日期；cycle / 分组依据等保留 dashboard_url 的 p_*（116/135 均可为天）
    filters = {
        "DateRange": {"start": start.isoformat(), "end": end.isoformat()},
    }
    df, _path = run_scrape_with_filters(
        CONFIG_PATH,
        filters,
        persist=False,
        dashboard_url=dashboard_url,
        target_columns=["*"],
    )
    return df


def sync_source(
    source_code: str = DEFAULT_SOURCE_CODE,
    *,
    force: bool = False,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    src = ensure_default_source()
    if source_code != DEFAULT_SOURCE_CODE:
        found = fetchone("SELECT * FROM da_sources WHERE code = %s", (source_code,))
        if not found:
            raise RuntimeError(f"未知数据源: {source_code}")
        src = found
    if not src.get("enabled"):
        return {"ok": False, "summary": "数据源已禁用", "status": "disabled"}

    run_id = execute(
        """
        INSERT INTO da_sync_runs (source_id, started_at, status, message)
        VALUES (%s, %s, 'running', %s)
        """,
        (src["id"], _now(), "manual" if force else "scheduled"),
    )

    try:
        fact_table = resolve_fact_table(src)
        if not _ident_ok(fact_table):
            raise RuntimeError(f"非法事实表名: {fact_table}")

        df = _scrape_dataframe(dashboard_url=str(src["dashboard_url"]), start=start, end=end)
        columns = [str(c) for c in list(df.columns)]
        records = df.to_dict(orient="records") if df is not None else []
        mapped_rows: list[dict[str, Any]] = []
        hashes: list[str] = []
        for rec in records:
            mapped = map_bi_row(dict(rec), columns)
            h = _row_hash(mapped)
            mapped["row_hash"] = h
            hashes.append(h)
            mapped_rows.append(mapped)
        content_hash = hashlib.sha256("|".join(sorted(hashes)).encode("utf-8")).hexdigest()
        observed = json.dumps(columns, ensure_ascii=False)

        prev_hash = src.get("last_content_hash")
        fresh = (
            (not force)
            and prev_hash
            and prev_hash == content_hash
            and int(src.get("last_row_count") or 0) == len(mapped_rows)
        )
        if fresh:
            execute(
                """
                UPDATE da_sync_runs
                SET finished_at=%s, status='skipped_fresh', row_count=%s, content_hash=%s,
                    was_update=0, message=%s, observed_columns_json=%s
                WHERE id=%s
                """,
                (_now(), len(mapped_rows), content_hash, "与库中一致，无需更新", observed, run_id),
            )
            execute(
                """
                UPDATE da_sources
                SET last_sync_at=%s, last_status='skipped_fresh', observed_columns_json=%s, updated_at=%s
                WHERE id=%s
                """,
                (_now(), observed, _now(), src["id"]),
            )
            return {
                "ok": True,
                "status": "skipped_fresh",
                "was_update": False,
                "row_count": len(mapped_rows),
                "content_hash": content_hash,
                "columns": columns,
                "fact_table": fact_table,
                "summary": f"已校验：{fact_table} 已是最新（{len(mapped_rows)} 行），未重复写入。",
                "sync_run_id": run_id,
                "db": ping(),
            }

        data_cols = FACT_DATA_COLUMNS.get(fact_table)
        if not data_cols:
            raise RuntimeError(f"未配置事实表写入列: {fact_table}")
        insert_cols = ("source_id", "sync_run_id", *data_cols, "row_hash", "extra_json", "scraped_at")
        update_cols = [c for c in data_cols if c not in {"stat_date", "is_total_row", "overview", "optimizer"}]
        update_cols.extend(["sync_run_id", "row_hash", "extra_json", "scraped_at"])
        placeholders = ", ".join(["%s"] * len(insert_cols))
        col_sql = ", ".join(f"`{c}`" for c in insert_cols)
        upd_sql = ", ".join(f"`{c}`=VALUES(`{c}`)" for c in update_cols)
        upsert_sql = f"""
            INSERT INTO `{fact_table}` ({col_sql})
            VALUES ({placeholders})
            ON DUPLICATE KEY UPDATE {upd_sql}
        """
        for m in mapped_rows:
            values: list[Any] = [src["id"], run_id]
            for c in data_cols:
                values.append(m.get(c))
            values.append(m.get("row_hash"))
            values.append(
                json.dumps(m.get("extra_json"), ensure_ascii=False) if m.get("extra_json") else None
            )
            values.append(_now())
            execute(upsert_sql, tuple(values))

        execute(
            """
            UPDATE da_sync_runs
            SET finished_at=%s, status='success', row_count=%s, content_hash=%s,
                was_update=1, message=%s, observed_columns_json=%s
            WHERE id=%s
            """,
            (_now(), len(mapped_rows), content_hash, f"写入/更新 {len(mapped_rows)} 行到 {fact_table}", observed, run_id),
        )
        execute(
            """
            UPDATE da_sources
            SET last_sync_at=%s, last_status='success', last_row_count=%s, last_content_hash=%s,
                observed_columns_json=%s, updated_at=%s
            WHERE id=%s
            """,
            (_now(), len(mapped_rows), content_hash, observed, _now(), src["id"]),
        )
        return {
            "ok": True,
            "status": "success",
            "was_update": True,
            "row_count": len(mapped_rows),
            "content_hash": content_hash,
            "columns": columns,
            "fact_table": fact_table,
            "summary": f"已同步到专用表 {fact_table}：{len(mapped_rows)} 行。",
            "sync_run_id": run_id,
            "db": ping(),
        }

    except Exception as exc:  # noqa: BLE001
        logger.exception("data analysis sync failed")
        msg = str(exc)
        if "403" in msg:
            msg = (
                f"{msg}（当前账号对该看板无 API 权限，请换有权限的账号/session，"
                f"或在数据源中禁用 {src.get('code')}）"
            )
        execute(
            "UPDATE da_sync_runs SET finished_at=%s, status='failed', message=%s WHERE id=%s",
            (_now(), msg, run_id),
        )
        execute(
            "UPDATE da_sources SET last_sync_at=%s, last_status='failed', updated_at=%s WHERE id=%s",
            (_now(), _now(), src["id"]),
        )
        return {"ok": False, "status": "failed", "summary": f"同步失败：{msg}", "sync_run_id": run_id}


def _row_to_item(r: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    metrics: dict[str, Any] = {}
    for field, label in _PAYLOAD_LABELS.items():
        if field not in r:
            continue
        val = r.get(field)
        if field in _DECIMAL_FIELDS:
            metrics[field] = float(val) if val is not None else None
            payload[label] = str(val) if val is not None else None
        else:
            payload[label] = val
    return {
        "business_date": r.get("stat_date").isoformat() if r.get("stat_date") else None,
        "is_total": bool(r.get("is_total_row")),
        "created_at": str(r.get("scraped_at") or ""),
        "payload": payload,
        "metrics": metrics,
    }


def query_preview(
    source_code: str = DEFAULT_SOURCE_CODE,
    limit: int = 100,
    *,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    src = fetchone("SELECT * FROM da_sources WHERE code = %s", (source_code,)) or ensure_default_source()
    fact_table = resolve_fact_table(src)
    if not _ident_ok(fact_table):
        raise RuntimeError(f"非法事实表名: {fact_table}")
    where = ["source_id = %s", "is_total_row = 0"]
    params: list[Any] = [src["id"]]
    if start is not None:
        where.append("stat_date >= %s")
        params.append(start)
    if end is not None:
        where.append("stat_date <= %s")
        params.append(end)
    params.append(max(1, min(int(limit or 100), 500)))
    rows = fetchall(
        f"""
        SELECT *
        FROM `{fact_table}`
        WHERE {' AND '.join(where)}
        ORDER BY stat_date DESC, id DESC
        LIMIT %s
        """,
        tuple(params),
    )
    items = [_row_to_item(r) for r in rows]

    total_row = fetchone(
        f"""
        SELECT *
        FROM `{fact_table}`
        WHERE source_id = %s AND is_total_row = 1
        ORDER BY id DESC
        LIMIT 1
        """,
        (src["id"],),
    )

    spend_sum = sum((i["metrics"].get("spend") or 0) for i in items)
    revenue_sum = sum((i["metrics"].get("revenue_d0") or 0) for i in items)
    cash_sum = sum((i["metrics"].get("cash_spend") or 0) for i in items)
    bonus_sum = sum((i["metrics"].get("bonus_spend") or 0) for i in items)
    subsidy_sum = sum((i["metrics"].get("subsidy_amount") or 0) for i in items)
    if items:
        analysis = {
            "basis": "filtered_daily",
            "days": len(items),
            "spend": spend_sum,
            "revenue_d0": revenue_sum,
            "cash_spend": cash_sum,
            "bonus_spend": bonus_sum,
            "subsidy_amount": subsidy_sum,
            "bonus_spend_ratio": (bonus_sum / spend_sum) if spend_sum else None,
            "roi0": (revenue_sum / spend_sum) if spend_sum else None,
            "cash_spend_roi0": (revenue_sum / cash_sum) if cash_sum else None,
        }
    elif total_row:
        t = _row_to_item(total_row)
        analysis = {
            "basis": "total_row",
            "days": 0,
            **{
                k: t["metrics"].get(k)
                for k in (
                    "spend",
                    "revenue_d0",
                    "cash_spend",
                    "bonus_spend",
                    "subsidy_amount",
                    "bonus_spend_ratio",
                    "roi0",
                    "cash_spend_roi0",
                )
            },
        }
    else:
        analysis = {"basis": "empty", "days": 0}

    return {
        "ok": True,
        "db": ping(),
        "fact_table": fact_table,
        "source": {
            k: src.get(k)
            for k in (
                "code",
                "name",
                "fact_table",
                "last_sync_at",
                "last_status",
                "last_row_count",
                "last_content_hash",
                "observed_columns_json",
            )
        },
        "filters": {
            "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None,
            "limit": limit,
        },
        "analysis": analysis,
        "total_row": _row_to_item(total_row) if total_row else None,
        "count": len(items),
        "items": items,
    }


def register_sync_jobs() -> None:
    for src in list_sources():
        code = src["code"]
        job_id = f"da_sync_{code}"
        if not src.get("enabled"):
            remove_job(job_id)
            continue
        cron = src.get("sync_cron") or "0 8 * * *"

        def _job(source_code: str = code) -> None:
            sync_source(source_code, force=False)

        upsert_cron_job(job_id, _job, cron)
