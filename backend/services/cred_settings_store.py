"""通用单行凭证配置表（satori + feishu 字段族）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from backend.db import ensure_schema, execute, fetchone
from backend.services.module_settings import (
    SECRET_PLACEHOLDER,
    env_first,
    pick_secret,
    public_secret_fields,
    resolve_cred,
)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# table -> { field: env_keys }
TABLE_SPECS: dict[str, dict[str, tuple[str, ...]]] = {
    "da_settings": {
        "satori_base_url": ("SATORI_BASE_URL", "BI_BASE_URL"),
        "satori_email": ("SATORI_EMAIL", "BI_EMAIL"),
        "satori_password": ("SATORI_PASSWORD", "BI_PASSWORD"),
        "satori_session_cookie": ("SATORI_SESSION_COOKIE", "BI_SESSION_COOKIE"),
    },
    "na_settings": {
        "satori_base_url": ("SATORI_BASE_URL", "BI_BASE_URL"),
        "satori_email": ("SATORI_EMAIL", "BI_EMAIL"),
        "satori_password": ("SATORI_PASSWORD", "BI_PASSWORD"),
        "satori_session_cookie": ("SATORI_SESSION_COOKIE", "BI_SESSION_COOKIE"),
        "satori_dashboard_url": ("NATIVE_SATORI_DASHBOARD_URL", "SATORI_DASHBOARD_URL"),
        "feishu_app_id": ("NATIVE_FEISHU_APP_ID", "FEISHU_APP_ID"),
        "feishu_app_secret": ("NATIVE_FEISHU_APP_SECRET", "FEISHU_APP_SECRET"),
        "feishu_bitable_url": ("NATIVE_FEISHU_BITABLE_URL", "FEISHU_BITABLE_URL"),
    },
    "as_settings": {
        "satori_base_url": ("SATORI_BASE_URL", "BI_BASE_URL"),
        "satori_email": ("SATORI_EMAIL", "BI_EMAIL"),
        "satori_password": ("SATORI_PASSWORD", "BI_PASSWORD"),
        "satori_session_cookie": ("SATORI_SESSION_COOKIE", "BI_SESSION_COOKIE"),
        "satori_dashboard_url": ("SATORI_DASHBOARD_URL",),
        "feishu_app_id": ("FEISHU_APP_ID",),
        "feishu_app_secret": ("FEISHU_APP_SECRET",),
        "feishu_bitable_url": ("FEISHU_BITABLE_URL",),
    },
    "td_settings": {
        "satori_base_url": ("SATORI_BASE_URL", "BI_BASE_URL"),
        "satori_email": ("SATORI_EMAIL", "BI_EMAIL"),
        "satori_password": ("SATORI_PASSWORD", "BI_PASSWORD"),
        "satori_session_cookie": ("SATORI_SESSION_COOKIE", "BI_SESSION_COOKIE"),
        "bi_output_dir": (),
        "feishu_app_id": ("FEISHU_APP_ID",),
        "feishu_app_secret": ("FEISHU_APP_SECRET",),
        "feishu_output_dir": (),
    },
}

SECRET_FIELDS = {
    "satori_password",
    "satori_session_cookie",
    "feishu_app_secret",
}


@dataclass(frozen=True)
class SatoriRuntimeSettings:
    source_table: str
    base_url: str
    email: str
    password: str
    session_cookie: str

    def as_config(self) -> dict[str, str]:
        return {
            "base_url": self.base_url,
            "email": self.email,
            "password": self.password,
            "session_cookie": self.session_cookie,
        }


def resolve_satori_runtime(table: str) -> SatoriRuntimeSettings:
    """Resolve one module's immutable Satori settings without mutating env."""
    from backend.integrations.satori_scraper.client import normalize_satori_base_url
    from project_env import bootstrap_env_first

    if table not in TABLE_SPECS:
        raise RuntimeError(f"未知配置表: {table}")
    row = ensure_row(table)

    def value(column: str) -> str:
        stored = str(row.get(column) or "").strip()
        if stored:
            return stored
        return bootstrap_env_first(*TABLE_SPECS[table].get(column, ()))

    return SatoriRuntimeSettings(
        source_table=table,
        base_url=normalize_satori_base_url(value("satori_base_url")),
        email=value("satori_email"),
        password=value("satori_password"),
        session_cookie=value("satori_session_cookie"),
    )


def validate_satori_runtime_tables() -> tuple[str, ...]:
    """Fail startup diagnostics when any module has an invalid Satori root."""
    tables = ("td_settings", "da_settings", "as_settings", "na_settings")
    for table in tables:
        resolve_satori_runtime(table)
    return tables


def ensure_row(table: str) -> dict[str, Any]:
    ensure_schema()
    if table not in TABLE_SPECS:
        raise RuntimeError(f"未知配置表: {table}")
    row = fetchone(f"SELECT * FROM `{table}` WHERE id = 1")
    if row:
        return row
    spec = TABLE_SPECS[table]
    cols = list(spec.keys())
    values: list[Any] = []
    for col, envs in spec.items():
        if col == "bi_output_dir":
            values.append("./data")
        elif col == "feishu_output_dir":
            values.append("./data/feishu")
        else:
            values.append(env_first(*envs) if envs else "")
    col_sql = ", ".join(["id", *cols, "updated_at"])
    ph = ", ".join(["%s"] * (len(cols) + 2))
    execute(
        f"INSERT INTO `{table}` ({col_sql}) VALUES ({ph})",
        (1, *values, _now()),
    )
    return fetchone(f"SELECT * FROM `{table}` WHERE id = 1") or {}


def public_row(table: str) -> dict[str, Any]:
    row = ensure_row(table)
    out: dict[str, Any] = {"updated_at": str(row.get("updated_at") or "") or None}
    for col in TABLE_SPECS[table]:
        raw = row.get(col) or ""
        if col in SECRET_FIELDS:
            info = public_secret_fields(str(raw) if raw else None)
            out[f"{col}_masked"] = info["masked"] or SECRET_PLACEHOLDER
            out[f"has_{col}"] = bool(info["has_secret"])
        else:
            out[col] = raw
    return out


def update_row(table: str, patch: dict[str, Any]) -> dict[str, Any]:
    row = ensure_row(table)
    spec = TABLE_SPECS[table]
    next_vals: dict[str, Any] = {}
    for col, envs in spec.items():
        if col not in patch or patch[col] is None:
            next_vals[col] = row.get(col) or ("./data" if col == "bi_output_dir" else "./data/feishu" if col == "feishu_output_dir" else "")
            continue
        incoming = patch[col]
        if col in SECRET_FIELDS:
            next_vals[col] = pick_secret(incoming, row.get(col), *envs)
        else:
            next_vals[col] = str(incoming).strip()
    sets = ", ".join(f"`{c}`=%s" for c in spec)
    execute(
        f"UPDATE `{table}` SET {sets}, updated_at=%s WHERE id=1",
        (*[next_vals[c] for c in spec], _now()),
    )
    return public_row(table)


def resolve_field(table: str, col: str) -> str:
    row = ensure_row(table)
    envs = TABLE_SPECS[table].get(col, ())
    return resolve_cred(row.get(col), *envs)


def apply_env_from_table(
    table: str,
    env_map: dict[str, str] | None = None,
    *,
    include_fields: set[str] | None = None,
) -> None:
    """把表中非空值写回 os.environ（供既有 scraper 读取）。"""
    import os

    row = ensure_row(table)
    for col, envs in TABLE_SPECS[table].items():
        if include_fields is not None and col not in include_fields:
            continue
        if col in ("bi_output_dir", "feishu_output_dir"):
            continue
        val = resolve_cred(row.get(col), *envs)
        if not val:
            continue
        targets = list(envs) if envs else []
        if env_map and col in env_map:
            targets = [env_map[col], *targets]
        for key in targets:
            if key:
                os.environ[key] = val
