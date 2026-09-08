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

DEFAULT_SOURCE_CODE = "satori_dash_135"
DEFAULT_DASHBOARD_ID = 135
DEFAULT_DASHBOARD_GROUP_ID = 11
# 默认源对应的手工事实表（一源一表；禁止运行时自动建表）
DEFAULT_FACT_TABLE = "bi_satori_dash_135"
ALLOWED_FACT_TABLES = {
    "satori_dash_116": "bi_satori_dash_116",
    "satori_dash_117": "bi_satori_dash_117",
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

# 117 与 135 同为「总览」分组的消耗类看板
FACT_DATA_COLUMNS["bi_satori_dash_117"] = FACT_DATA_COLUMNS["bi_satori_dash_135"]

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

DEFAULT_DASHBOARD_URL_117 = (
    "https://satori-bi.shortswave.com/dashboard_group/11/117"
    "?p_Book%20Category=%5B%22%E9%85%8D%E9%9F%B3%E5%89%A7%22%2C%22%E8%87%AA%E5%88%B6AI%E5%89%A7%22%2C%22TT%E5%89%A7%22%2C%22%E5%A4%96%E9%83%A8%E5%90%88%E4%BD%9C%E5%89%A7%EF%BC%88AI%EF%BC%89%22%2C%22%E5%A4%96%E9%87%87%E7%9C%9F%E4%BA%BA%E5%89%A7%22%2C%22%E5%85%B6%E4%BB%96%22%5D"
    "&p_Book%20Language=%5B%22ALL%22%5D"
    "&p_DateRange=d_last_14_days_exclude_today"
    "&p_appcode=%5B%22A1160%22%2C%22A1167%22%2C%22A1168%22%2C%22A1172%22%2C%22A1173%22%2C%22A1177%22%2C%22A1178%22%2C%22A1179%22%2C%22A1180%22%2C%22A1181%22%2C%22A1182%22%2C%22A1193%22%2C%22A1244%22%5D"
    "&p_copyright=%5B%22ALL%22%5D"
    "&p_cycle=%E5%A4%A9"
    "&p_drama_id=%5B%22ALL%22%5D"
    "&p_%E4%B8%AD%E6%96%87%E5%90%8D=%5B%22ALL%22%5D"
    "&p_%E5%88%86%E7%BB%84%E4%BE%9D%E6%8D%AE=%5B%22%E6%80%BB%E8%A7%88%22%5D"
    "&p_%E6%98%AF%E5%90%A6%E4%BD%BF%E7%94%A8%E5%95%86%E5%93%81%E5%BA%93=ALL"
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
    """返回数据源绑定的事实表名；需为 bi_satori_dash_<id> 形态。"""
    code = str(src.get("code") or "")
    configured = (src.get("fact_table") or "").strip()
    expected = ALLOWED_FACT_TABLES.get(code)
    table = configured or expected or ""
    if not table or not _ident_ok(table):
        raise RuntimeError(
            f"数据源 {code or '?'} 未配置合法 fact_table。"
        )
    if not re.fullmatch(r"bi_satori_dash_\d+", table):
        raise RuntimeError(f"非法事实表名: {table}（应为 bi_satori_dash_<看板ID>）")
    if expected and table != expected:
        raise RuntimeError(f"数据源 {code} 的 fact_table 应为 {expected}，当前为 {table}")
    return table


def fact_data_columns(fact_table: str) -> tuple[str, ...]:
    """写入列：已知表白名单优先，其它新建表默认走 135 字段集（可按 schema_kind 覆盖）。"""
    if fact_table in FACT_DATA_COLUMNS:
        return FACT_DATA_COLUMNS[fact_table]
    # 运行时注册（create_source 写入）
    return FACT_DATA_COLUMNS.get(fact_table) or FACT_DATA_COLUMNS[DEFAULT_FACT_TABLE]


SCHEMA_KIND_COLUMNS: dict[str, tuple[str, ...]] = {
    "optimizer": FACT_DATA_COLUMNS["bi_satori_dash_116"],
    "spend": FACT_DATA_COLUMNS["bi_satori_dash_135"],
}


def _ensure_fact_table_ddl(fact_table: str, *, schema_kind: str, dashboard_id: int) -> None:
    """按模板创建专用事实表（幂等）。"""
    if not _ident_ok(fact_table):
        raise RuntimeError(f"非法事实表名: {fact_table}")
    kind = schema_kind if schema_kind in SCHEMA_KIND_COLUMNS else "spend"
    # 注册列映射，供本次进程同步使用
    FACT_DATA_COLUMNS[fact_table] = SCHEMA_KIND_COLUMNS[kind]
    uk = f"uk_{dashboard_id}_natural"
    uh = f"uk_{dashboard_id}_hash"
    kd = f"idx_{dashboard_id}_date"
    if kind == "optimizer":
        ddl = f"""
        CREATE TABLE IF NOT EXISTS `{fact_table}` (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          source_id BIGINT UNSIGNED NOT NULL,
          sync_run_id BIGINT UNSIGNED NOT NULL,
          stat_date DATE NULL,
          is_total_row TINYINT NOT NULL DEFAULT 0,
          optimizer VARCHAR(128) NULL,
          spend DECIMAL(20, 6) NULL,
          revenue_d0 DECIMAL(20, 6) NULL,
          roi0 DECIMAL(20, 8) NULL,
          gp1 DECIMAL(20, 6) NULL,
          row_hash CHAR(64) NOT NULL,
          extra_json JSON NULL,
          scraped_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
          PRIMARY KEY (id),
          UNIQUE KEY `{uk}` (is_total_row, stat_date, optimizer),
          UNIQUE KEY `{uh}` (row_hash),
          KEY `{kd}` (stat_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    else:
        ddl = f"""
        CREATE TABLE IF NOT EXISTS `{fact_table}` (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          source_id BIGINT UNSIGNED NOT NULL,
          sync_run_id BIGINT UNSIGNED NOT NULL,
          stat_date DATE NULL,
          is_total_row TINYINT NOT NULL DEFAULT 0,
          rn INT NULL,
          overview VARCHAR(64) NULL,
          spend DECIMAL(20, 6) NULL,
          revenue_d0 DECIMAL(20, 6) NULL,
          conversions DECIMAL(20, 6) NULL,
          cash_spend DECIMAL(20, 6) NULL,
          bonus_spend DECIMAL(20, 6) NULL,
          diff_amount DECIMAL(20, 6) NULL,
          bonus_spend_ratio DECIMAL(20, 10) NULL,
          subsidy_amount DECIMAL(20, 6) NULL,
          roi0 DECIMAL(20, 8) NULL,
          cash_spend_roi0 DECIMAL(20, 8) NULL,
          row_hash CHAR(64) NOT NULL,
          extra_json JSON NULL,
          scraped_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
          PRIMARY KEY (id),
          UNIQUE KEY `{uk}` (is_total_row, stat_date, overview),
          UNIQUE KEY `{uh}` (row_hash),
          KEY `{kd}` (stat_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    execute(ddl)


def create_source(
    *,
    name: str,
    dashboard_url: str,
    sync_cron: str = "0 8 * * *",
    schema_kind: str = "spend",
    enabled: bool = True,
) -> dict[str, Any]:
    """从看板 URL 新建数据源，并创建对应事实表。"""
    ensure_default_source()
    from backend.integrations.satori_scraper.url_parser import parse_dashboard_url

    n = (name or "").strip()
    if not n:
        raise RuntimeError("名称不能为空")
    if len(n) > 128:
        raise RuntimeError("名称过长")
    url = (dashboard_url or "").strip()
    if not url:
        raise RuntimeError("dashboard_url 不能为空")
    try:
        parsed = parse_dashboard_url(url)
    except ValueError as exc:
        raise RuntimeError(f"无效的仪表盘 URL：{exc}") from exc
    dash_id = int(parsed["dashboard_id"])
    group_id = int(parsed["group_id"])
    code = f"satori_dash_{dash_id}"
    fact_table = f"bi_satori_dash_{dash_id}"
    if fetchone("SELECT id FROM da_sources WHERE code = %s", (code,)):
        raise RuntimeError(f"数据源已存在: {code}")
    if fetchone("SELECT id FROM da_sources WHERE fact_table = %s", (fact_table,)):
        raise RuntimeError(f"事实表已被占用: {fact_table}")

    kind = (schema_kind or "spend").strip().lower()
    if kind not in SCHEMA_KIND_COLUMNS:
        raise RuntimeError("schema_kind 仅支持 spend（赠金/消耗）或 optimizer（优化师）")
    cron = (sync_cron or "0 8 * * *").strip()
    if len(cron.split()) != 5:
        raise RuntimeError("sync_cron 应为 5 段表达式，如 0 8 * * *")

    _ensure_fact_table_ddl(fact_table, schema_kind=kind, dashboard_id=dash_id)
    # 内置白名单同步扩展，供旧校验路径兼容
    ALLOWED_FACT_TABLES[code] = fact_table

    execute(
        """
        INSERT INTO da_sources
          (code, name, dashboard_id, dashboard_group_id, dashboard_url, fact_table,
           schema_kind, enabled, sync_cron, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            code,
            n,
            dash_id,
            group_id,
            url,
            fact_table,
            kind,
            1 if enabled else 0,
            cron,
            _now(),
        ),
    )
    try:
        register_sync_jobs()
    except Exception:  # noqa: BLE001
        logger.exception("re-register sync jobs after create_source failed")
    return get_source(code)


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


def ensure_da_settings() -> dict[str, Any]:
    ensure_schema()
    row = fetchone("SELECT * FROM da_settings WHERE id = 1")
    if row:
        return row
    payload = (
        env_first("SATORI_BASE_URL"),
        env_first("SATORI_EMAIL"),
        env_first("SATORI_PASSWORD"),
        env_first("SATORI_SESSION_COOKIE") or None,
        _now(),
    )
    execute(
        """
        INSERT INTO da_settings
          (id, satori_base_url, satori_email, satori_password, satori_session_cookie, updated_at)
        VALUES (1, %s, %s, %s, %s, %s)
        """,
        payload,
    )
    return fetchone("SELECT * FROM da_settings WHERE id = 1") or {}


def get_da_settings_public() -> dict[str, Any]:
    row = ensure_da_settings()
    pwd = public_secret_fields(row.get("satori_password"))
    cookie = public_secret_fields(row.get("satori_session_cookie"))
    return {
        "satori_base_url": row.get("satori_base_url") or "",
        "satori_email": row.get("satori_email") or "",
        "satori_password_masked": pwd["masked"] or SECRET_PLACEHOLDER,
        "has_satori_password": bool(pwd["has_secret"]),
        "satori_session_cookie_masked": cookie["masked"] or SECRET_PLACEHOLDER,
        "has_satori_session_cookie": bool(cookie["has_secret"]),
        "updated_at": str(row.get("updated_at") or "") or None,
    }


def update_da_settings(
    *,
    satori_base_url: str | None = None,
    satori_email: str | None = None,
    satori_password: str | None = None,
    satori_session_cookie: str | None = None,
) -> dict[str, Any]:
    row = ensure_da_settings()
    base = satori_base_url if satori_base_url is not None else (row.get("satori_base_url") or "")
    email = satori_email if satori_email is not None else (row.get("satori_email") or "")
    password = pick_secret(satori_password, row.get("satori_password"), "SATORI_PASSWORD")
    cookie = pick_secret(
        satori_session_cookie,
        row.get("satori_session_cookie"),
        "SATORI_SESSION_COOKIE",
    )
    execute(
        """
        UPDATE da_settings
        SET satori_base_url=%s, satori_email=%s, satori_password=%s,
            satori_session_cookie=%s, updated_at=%s
        WHERE id=1
        """,
        (str(base).strip(), str(email).strip(), password, cookie or None, _now()),
    )
    return get_da_settings_public()


def import_chrome_session(*, persist: bool = True) -> dict[str, Any]:
    """从本机 Chrome 读取 Satori session，可选写入 da_settings。"""
    from backend.integrations.chrome_session import read_satori_session_from_chrome

    row = ensure_da_settings()
    base = resolve_cred(row.get("satori_base_url"), "SATORI_BASE_URL") or "https://satori-bi.shortswave.com"
    cookie = read_satori_session_from_chrome(base)
    if persist:
        public = update_da_settings(satori_session_cookie=cookie)
        _apply_da_satori_env()
        return {
            **public,
            "imported": True,
            "source": "chrome",
            "message": "已从本机 Chrome 导入 session 并写入配置",
        }
    return {
        **get_da_settings_public(),
        "imported": True,
        "source": "chrome",
        "satori_session_cookie": cookie,
        "message": "已从本机 Chrome 读取 session（未落库）",
    }


def try_refresh_session_from_chrome() -> bool:
    """同步前尽量用 Chrome 里的新 session 覆盖；失败则静默跳过。"""
    try:
        import_chrome_session(persist=True)
        logger.info("已从本机 Chrome 刷新 Satori session")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.info("跳过 Chrome session 自动导入: %s", exc)
        return False


def _apply_da_satori_env() -> None:
    """把 da_settings 注入进程环境，供 scraper load_config 读取。"""
    row = ensure_da_settings()
    mapping = {
        "SATORI_BASE_URL": resolve_cred(row.get("satori_base_url"), "SATORI_BASE_URL"),
        "SATORI_EMAIL": resolve_cred(row.get("satori_email"), "SATORI_EMAIL"),
        "SATORI_PASSWORD": resolve_cred(row.get("satori_password"), "SATORI_PASSWORD"),
        "SATORI_SESSION_COOKIE": resolve_cred(row.get("satori_session_cookie"), "SATORI_SESSION_COOKIE"),
    }
    for key, val in mapping.items():
        if val:
            os.environ[key] = val
        elif key == "SATORI_SESSION_COOKIE":
            os.environ.pop(key, None)


def _persist_sync_artifact(
    *,
    source_code: str,
    run_id: int,
    status: str,
    columns: list[str],
    mapped_rows: list[dict[str, Any]],
    meta: dict[str, Any],
) -> str | None:
    try:
        day = datetime.now().strftime("%Y-%m-%d")
        folder = module_data_dir("tools", "data-analysis", source_code, day, f"sync_{run_id}")
        write_json(folder / "meta.json", {"status": status, "columns": columns, **meta})
        # 预览 CSV（前 200 行）
        import csv

        preview_rows = mapped_rows[:200]
        if preview_rows:
            fieldnames = list(preview_rows[0].keys())
            with (folder / "preview.csv").open("w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
                writer.writeheader()
                for row in preview_rows:
                    writer.writerow({k: row.get(k) for k in fieldnames})
        write_text(folder / "README.txt", f"data-analysis sync {source_code} run={run_id} status={status}\n")
        return str(folder)
    except Exception:  # noqa: BLE001
        logger.exception("failed to persist data-analysis artifact")
        return None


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
    ensure_da_settings()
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
            "schema_kind": "optimizer",
            "enabled": 1,
        },
        {
            "code": "satori_dash_117",
            "name": "精品系列数据_minis",
            "dashboard_id": 117,
            "dashboard_group_id": 11,
            "dashboard_url": DEFAULT_DASHBOARD_URL_117,
            "fact_table": "bi_satori_dash_117",
            "schema_kind": "spend",
            # 本账号对 117 常无 API 权限；默认禁用，有权限后再在「数据源」里启用
            "enabled": 0,
        },
        {
            "code": "satori_dash_135",
            "name": "赠金和消耗数据_minis",
            "dashboard_id": 135,
            "dashboard_group_id": 11,
            "dashboard_url": url_135,
            "fact_table": "bi_satori_dash_135",
            "schema_kind": "spend",
            "enabled": 1,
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
            if spec["code"] == "satori_dash_117" and not (row.get("dashboard_url") or "").strip():
                patches.append("dashboard_url=%s")
                vals.append(spec["dashboard_url"])
            if patches:
                vals.append(spec["code"])
                execute(
                    f"UPDATE da_sources SET {', '.join(patches)} WHERE code=%s",
                    tuple(vals),
                )
            continue
        # 新建源时确保事实表存在（117 等增量源）
        try:
            _ensure_fact_table_ddl(
                spec["fact_table"],
                schema_kind=str(spec.get("schema_kind") or "spend"),
                dashboard_id=int(spec["dashboard_id"]),
            )
        except Exception:  # noqa: BLE001
            logger.exception("ensure fact table failed for %s", spec["code"])
        execute(
            """
            INSERT INTO da_sources
              (code, name, dashboard_id, dashboard_group_id, dashboard_url, fact_table,
               schema_kind, enabled, sync_cron)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                spec["code"],
                spec["name"],
                spec["dashboard_id"],
                spec["dashboard_group_id"],
                spec["dashboard_url"],
                spec["fact_table"],
                spec.get("schema_kind") or "spend",
                int(spec.get("enabled", 1)),
                "0 8 * * *",
            ),
        )
    return fetchone("SELECT * FROM da_sources WHERE code = %s", (DEFAULT_SOURCE_CODE,)) or {}


def list_sources() -> list[dict[str, Any]]:
    ensure_default_source()
    rows = fetchall("SELECT * FROM da_sources ORDER BY id")
    for row in rows:
        code = str(row.get("code") or "")
        table = str(row.get("fact_table") or "")
        kind = str(row.get("schema_kind") or "").strip().lower()
        if code and table:
            ALLOWED_FACT_TABLES.setdefault(code, table)
            if table not in FACT_DATA_COLUMNS:
                if kind == "optimizer" or table == "bi_satori_dash_116":
                    FACT_DATA_COLUMNS[table] = SCHEMA_KIND_COLUMNS["optimizer"]
                else:
                    FACT_DATA_COLUMNS[table] = SCHEMA_KIND_COLUMNS["spend"]
    return rows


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

    _apply_da_satori_env()
    # 本机 Chrome 已登录时优先用最新 session，减少手工粘贴
    try_refresh_session_from_chrome()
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
                "artifact_dir": _persist_sync_artifact(
                    source_code=str(src.get("code") or source_code),
                    run_id=run_id,
                    status="skipped_fresh",
                    columns=columns,
                    mapped_rows=mapped_rows,
                    meta={"fact_table": fact_table, "was_update": False, "content_hash": content_hash},
                ),
            }

        data_cols = fact_data_columns(fact_table)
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
            "artifact_dir": _persist_sync_artifact(
                source_code=str(src.get("code") or source_code),
                run_id=run_id,
                status="success",
                columns=columns,
                mapped_rows=mapped_rows,
                meta={"fact_table": fact_table, "was_update": True, "content_hash": content_hash},
            ),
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
    params.append(max(1, min(int(limit or 100), 5000)))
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
        distinct_days = len({i.get("business_date") for i in items if i.get("business_date")})
        analysis = {
            "basis": "filtered_daily",
            "days": distinct_days,
            "rows": len(items),
            "spend": spend_sum,
            "revenue_d0": revenue_sum,
            "cash_spend": cash_sum,
            "bonus_spend": bonus_sum,
            "subsidy_amount": subsidy_sum,
            "bonus_spend_ratio": (bonus_sum / spend_sum) if spend_sum else None,
            "roi0": (revenue_sum / spend_sum) if spend_sum else None,
            "cash_spend_roi0": (revenue_sum / cash_sum) if cash_sum else None,
            "schema_kind": str(src.get("schema_kind") or "spend"),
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


def schedule_status(source_code: str | None = None) -> dict[str, Any]:
    """当前数据源的定时同步注册状态。"""
    src = get_source(source_code) if source_code else ensure_default_source()
    code = str(src.get("code") or "")
    job_id = f"da_sync_{code}"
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
        logger.exception("read da schedule status failed job=%s", job_id)
    enabled = bool(src.get("enabled", 1))
    return {
        "job_id": job_id,
        "enabled": enabled,
        "cron": src.get("sync_cron") or "0 8 * * *",
        "registered": registered and enabled,
        "next_run_at": next_run if enabled else None,
        "timezone": "Asia/Shanghai",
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
