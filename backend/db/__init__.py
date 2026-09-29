"""MySQL 连接（数据分析 / 自动推送）。

环境变量：
  MYSQL_HOST / MYSQL_PORT / MYSQL_USER / MYSQL_PASSWORD / MYSQL_DATABASE
或完整：
  MYSQL_DSN=mysql://user:pass@host:3306/tool_platform
"""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from typing import Any, Iterable, Iterator
from urllib.parse import unquote, urlparse

_SCHEMA_READY = False


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None or str(value).strip() == "":
        return default
    return str(value).strip()


def mysql_settings() -> dict[str, Any]:
    try:
        from project_env import load_dotenv

        load_dotenv()
    except Exception:  # noqa: BLE001
        pass
    dsn = _env("MYSQL_DSN") or _env("EVA_MYSQL_DSN")
    if dsn:
        # mysql://user:pass@host:3306/db
        parsed = urlparse(dsn)
        if parsed.scheme not in ("mysql", "mysql+pymysql"):
            raise RuntimeError("MYSQL_DSN 仅支持 mysql:// 或 mysql+pymysql://")
        settings = {
            "host": parsed.hostname or "127.0.0.1",
            "port": int(parsed.port or 3306),
            "user": unquote(parsed.username or "root"),
            "password": unquote(parsed.password or ""),
            "database": (parsed.path or "/tool_platform").lstrip("/") or "tool_platform",
            "charset": "utf8mb4",
        }
    else:
        settings = {
            "host": _env("MYSQL_HOST", "127.0.0.1"),
            "port": int(_env("MYSQL_PORT", "3306") or "3306"),
            "user": _env("MYSQL_USER", "root"),
            "password": _env("MYSQL_PASSWORD", "") or "",
            "database": _env("MYSQL_DATABASE", "tool_platform"),
            "charset": "utf8mb4",
        }
    if (_env("EVA_ENV", "development") or "development").lower() == "production":
        explicit_db = bool(dsn) or all(os.getenv(key, "").strip() for key in ("MYSQL_HOST", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DATABASE"))
        if not explicit_db:
            raise RuntimeError("生产环境必须显式配置 MYSQL_DSN 或完整 MYSQL_*，禁止使用开发默认数据库")
        if not settings["password"]:
            raise RuntimeError("生产环境 MySQL 密码不能为空")
        if _env("EVA_COOKIE_SECURE", "0") != "1":
            raise RuntimeError("生产环境必须设置 EVA_COOKIE_SECURE=1")
    return settings


def connection_timeouts() -> dict[str, int]:
    def bounded(name: str, default: int, maximum: int) -> int:
        try:
            return max(1, min(int(_env(name, str(default)) or default), maximum))
        except (TypeError, ValueError):
            return default

    return {
        "connect": bounded("EVA_MYSQL_CONNECT_TIMEOUT_SECONDS", 3, 15),
        "read": bounded("EVA_MYSQL_READ_TIMEOUT_SECONDS", 10, 60),
        "write": bounded("EVA_MYSQL_WRITE_TIMEOUT_SECONDS", 10, 60),
    }


def connect(
    *,
    connect_timeout_seconds: int | None = None,
    read_timeout_seconds: int | None = None,
    write_timeout_seconds: int | None = None,
):
    try:
        import pymysql
        from pymysql.cursors import DictCursor
    except ImportError as exc:
        raise RuntimeError("请安装 pymysql：pip install pymysql") from exc

    cfg = mysql_settings()
    timeouts = connection_timeouts()
    return pymysql.connect(
        host=cfg["host"],
        port=cfg["port"],
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        charset=cfg["charset"],
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=connect_timeout_seconds or timeouts["connect"],
        read_timeout=read_timeout_seconds or timeouts["read"],
        write_timeout=write_timeout_seconds or timeouts["write"],
    )


@contextmanager
def db_conn(
    *,
    connect_timeout_seconds: int | None = None,
    read_timeout_seconds: int | None = None,
    write_timeout_seconds: int | None = None,
) -> Iterator[Any]:
    conn = connect(
        connect_timeout_seconds=connect_timeout_seconds,
        read_timeout_seconds=read_timeout_seconds,
        write_timeout_seconds=write_timeout_seconds,
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_schema() -> None:
    """执行 004 / 010 建表（幂等），并兼容补齐 fact_table / 一源一表。"""
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    from backend.paths import PROJECT_ROOT

    def _run_sql_file(cur: Any, rel: str) -> None:
        sql_path = PROJECT_ROOT / "database" / rel
        if not sql_path.exists():
            return
        text = sql_path.read_text(encoding="utf-8")
        lines = []
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("--"):
                continue
            if s.upper().startswith("USE "):
                continue
            lines.append(line)
        blob = "\n".join(lines)
        statements = [s.strip() for s in blob.split(";") if s.strip()]
        for stmt in statements:
            try:
                cur.execute(stmt)
            except Exception:
                pass

    with db_conn(read_timeout_seconds=8, write_timeout_seconds=8) as conn:
        with conn.cursor() as cur:
            if _schema_is_current(cur):
                _SCHEMA_READY = True
                return
            _run_sql_file(cur, "004_data_analysis_and_push.sql")
            _run_sql_file(cur, "010_module_settings.sql")
            _run_sql_file(cur, "011_platform_store.sql")
            # 兼容旧 da_sources：补 fact_table
            cur.execute(
                """
                SELECT COUNT(*) AS c FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'da_sources' AND COLUMN_NAME = 'fact_table'
                """
            )
            row = cur.fetchone() or {}
            if int(row.get("c") or 0) == 0:
                cur.execute(
                    "ALTER TABLE da_sources ADD COLUMN fact_table VARCHAR(64) NULL "
                    "COMMENT '本源专用事实表名' AFTER dashboard_url"
                )
            # 自动推送规则：日期筛选
            for col, ddl in (
                (
                    "filter_start_date",
                    "ALTER TABLE ap_push_rules ADD COLUMN filter_start_date DATE NULL "
                    "COMMENT '推送数据起始日期' AFTER top_n",
                ),
                (
                    "filter_end_date",
                    "ALTER TABLE ap_push_rules ADD COLUMN filter_end_date DATE NULL "
                    "COMMENT '推送数据结束日期' AFTER filter_start_date",
                ),
            ):
                cur.execute(
                    """
                    SELECT COUNT(*) AS c FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA = DATABASE()
                      AND TABLE_NAME = 'ap_push_rules' AND COLUMN_NAME = %s
                    """,
                    (col,),
                )
                crow = cur.fetchone() or {}
                if int(crow.get("c") or 0) == 0:
                    try:
                        cur.execute(ddl)
                    except Exception:
                        pass
            # 自动推送模块配置：默认接收人
            for col, ddl in (
                (
                    "default_receive_id_type",
                    "ALTER TABLE ap_settings ADD COLUMN default_receive_id_type VARCHAR(32) NOT NULL "
                    "DEFAULT 'email' AFTER feishu_app_secret",
                ),
                (
                    "default_recipients_json",
                    "ALTER TABLE ap_settings ADD COLUMN default_recipients_json JSON NULL "
                    "AFTER default_receive_id_type",
                ),
            ):
                cur.execute(
                    """
                    SELECT COUNT(*) AS c FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA = DATABASE()
                      AND TABLE_NAME = 'ap_settings' AND COLUMN_NAME = %s
                    """,
                    (col,),
                )
                crow = cur.fetchone() or {}
                if int(crow.get("c") or 0) == 0:
                    try:
                        cur.execute(ddl)
                    except Exception:
                        pass
            # 数据分析：schema_kind
            cur.execute(
                """
                SELECT COUNT(*) AS c FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'da_sources' AND COLUMN_NAME = 'schema_kind'
                """
            )
            crow = cur.fetchone() or {}
            if int(crow.get("c") or 0) == 0:
                try:
                    cur.execute(
                        "ALTER TABLE da_sources ADD COLUMN schema_kind VARCHAR(32) NOT NULL "
                        "DEFAULT 'spend' COMMENT 'spend|optimizer' AFTER fact_table"
                    )
                    cur.execute(
                        "UPDATE da_sources SET schema_kind='optimizer' WHERE code='satori_dash_116'"
                    )
                except Exception:
                    pass
            cur.execute("DROP TABLE IF EXISTS bi_drama_daily")
            cur.execute("DROP TABLE IF EXISTS bi_bonus_spend_daily")
            # Agent 会话消息列
            cur.execute(
                """
                SELECT COUNT(*) AS c FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'ag_runs' AND COLUMN_NAME = 'messages_json'
                """
            )
            crow = cur.fetchone() or {}
            if int(crow.get("c") or 0) == 0:
                try:
                    cur.execute(
                        "ALTER TABLE ag_runs ADD COLUMN messages_json JSON NULL "
                        "AFTER payload"
                    )
                except Exception:
                    pass
    _SCHEMA_READY = True


def _schema_is_current(cur: Any) -> bool:
    """Fast path for an already migrated installation.

    Replaying every CREATE/ALTER/DROP statement at each process start caused
    metadata-lock waits over LAN MySQL and kept the API unavailable.  Keep the
    migration path for new/older databases, but avoid DDL when all required
    tables and compatibility columns are already present.
    """
    tables = (
        "da_sources", "da_sync_runs", "bi_satori_dash_116", "bi_satori_dash_135",
        "ap_push_rules", "ap_push_runs", "ap_settings", "da_settings",
        "as_settings", "na_settings", "td_settings", "ag_settings",
        "pf_documents", "ag_runs",
    )
    table_placeholders = ",".join(["%s"] * len(tables))
    cur.execute(
        f"SELECT COUNT(DISTINCT TABLE_NAME) AS c FROM information_schema.TABLES "
        f"WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN ({table_placeholders})",
        tables,
    )
    if int((cur.fetchone() or {}).get("c") or 0) != len(tables):
        return False

    columns = (
        ("da_sources", "fact_table"),
        ("da_sources", "schema_kind"),
        ("ap_push_rules", "filter_start_date"),
        ("ap_push_rules", "filter_end_date"),
        ("ap_settings", "default_receive_id_type"),
        ("ap_settings", "default_recipients_json"),
        ("ag_runs", "messages_json"),
    )
    predicates = " OR ".join(["(TABLE_NAME=%s AND COLUMN_NAME=%s)"] * len(columns))
    params = tuple(value for pair in columns for value in pair)
    cur.execute(
        "SELECT COUNT(*) AS c FROM information_schema.COLUMNS "
        f"WHERE TABLE_SCHEMA=DATABASE() AND ({predicates})",
        params,
    )
    return int((cur.fetchone() or {}).get("c") or 0) == len(columns)


def fetchall(sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    ensure_schema()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            return list(cur.fetchall() or [])


def fetchone(sql: str, params: Iterable[Any] = ()) -> dict[str, Any] | None:
    ensure_schema()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            row = cur.fetchone()
            return dict(row) if row else None


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    ensure_schema()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            return int(cur.lastrowid or 0)


def executemany(sql: str, seq: list[tuple[Any, ...]]) -> None:
    ensure_schema()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.executemany(sql, seq)


def ping() -> dict[str, Any]:
    cfg = mysql_settings()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 AS ok, DATABASE() AS db")
            row = cur.fetchone() or {}
    return {
        "ok": True,
        "host": cfg["host"],
        "port": cfg["port"],
        "database": row.get("db") or cfg["database"],
        "user": cfg["user"],
    }
