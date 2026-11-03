"""配置读写与抓取流程辅助函数。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping

import yaml

from .client import SatoriClient
from .file_manager import (
    build_date_subdir,
    delete_all_output_files,
    delete_output_file,
    delete_output_files,
    delete_files_by_date,
    list_output_files as list_data_files,
    save_dataframe,
)
from .scraper import (
    DEFAULT_TARGET_COLUMNS,
    _extract_date_subdir,
    _resolve_daterange,
    find_table_widgets,
    merge_config_from_url,
    scrape_dashboard,
)


DEFAULT_CONFIG_PATH = "config.yaml"
APPCODE_OPTIONS = ["A1177", "A1181", "A1182"]
CYCLE_OPTIONS = ["天", "周", "月", "季", "累计"]


def load_config_raw(config_path: str = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """读取 YAML 种子（兼容旧部署）；密钥不依赖此文件。"""
    path = Path(config_path)
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_config(config_path: str = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    config = load_config_raw(config_path)
    try:
        from project_env import apply_env_overrides

        config = apply_env_overrides(config)
    except ImportError:
        pass
    try:
        from backend.services.platform_store import apply_docs_to_config, migrate_yaml_once

        migrate_yaml_once(config_path)
        config = apply_docs_to_config(config)
    except Exception:  # noqa: BLE001
        pass
    return config


def save_config(config: dict[str, Any], config_path: str = DEFAULT_CONFIG_PATH) -> None:
    """业务配置写入 MySQL；YAML 仅作可选备份种子（不含密钥）。"""
    try:
        from backend.services.platform_store import persist_root_business

        persist_root_business(config)
    except Exception:  # noqa: BLE001
        # 回退：仍写 YAML，避免完全丢配置
        path = Path(config_path)
        to_save = dict(config)
        raw = load_config_raw(config_path) if path.exists() else {}
        merged = dict(raw)
        for key, value in to_save.items():
            if key in ("email", "password", "session_cookie", "base_url"):
                continue
            if key == "feishu" and isinstance(value, dict):
                feishu = dict(merged.get("feishu") or {})
                for fk, fv in value.items():
                    if fk in ("app_id", "app_secret"):
                        continue
                    feishu[fk] = fv
                merged["feishu"] = feishu
                continue
            merged[key] = value
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            yaml.safe_dump(merged, f, allow_unicode=True, sort_keys=False)
        return


def get_effective_config(
    config_path: str = DEFAULT_CONFIG_PATH,
    filters_override: dict[str, Any] | None = None,
    runtime_config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    config = merge_config_from_url(load_config(config_path))
    if filters_override:
        config["filters"] = filters_override
    if runtime_config:
        # Request-local values always win over process environment and business
        # documents. Copy them into this request only; never mutate os.environ.
        for key in ("base_url", "email", "password", "session_cookie"):
            if key in runtime_config:
                config[key] = runtime_config[key]
    return config


def build_filters(
    start_date: date,
    end_date: date,
    cycle: str,
    appcodes: list[str],
    copyright_values: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "appcode": appcodes,
        "copyright": copyright_values or ["ALL"],
        "cycle": cycle,
        "daterange": {
            "start": start_date.strftime("%Y-%m-%d"),
            "end": end_date.strftime("%Y-%m-%d"),
        },
    }


def update_config_filters(
    config_path: str,
    filters: dict[str, Any],
    schedule_enabled: bool | None = None,
    schedule_time: str | None = None,
) -> dict[str, Any]:
    config = load_config(config_path)
    config["filters"] = filters
    if schedule_enabled is not None:
        config.setdefault("schedule", {})["enabled"] = schedule_enabled
    if schedule_time is not None:
        config.setdefault("schedule", {})["time"] = schedule_time
    save_config(config, config_path)
    return config


def create_client(config: dict[str, Any]) -> SatoriClient:
    session_cookie = (config.get("session_cookie") or "").strip() or None
    dashboard_id = config.get("dashboard_id")
    client = SatoriClient(config["base_url"], session_cookie=session_cookie)
    if session_cookie:
        if client.verify_session(dashboard_id=dashboard_id):
            return client
        # Cookie 失效：尝试邮箱密码；仍失败则给出明确提示
        email = (config.get("email") or "").strip()
        password = (config.get("password") or "").strip()
        if email and password:
            try:
                client.login(email, password)
                if dashboard_id is not None and not client.verify_session(
                    dashboard_id=dashboard_id
                ):
                    raise RuntimeError("登录成功但无法读取目标 Dashboard JSON API")
                return client
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(
                    "session_cookie 无效，且邮箱密码登录失败。"
                    "请在 Chrome 保持登录后点「从本机 Chrome 导入」，或更新 Cookie。"
                    f" 详情: {exc}"
                ) from exc
        raise RuntimeError(
            "session_cookie 无效。请在 Chrome 登录 BI 后导入 session，或配置邮箱密码。"
        )
    client.login(config["email"], config["password"])
    if dashboard_id is not None and not client.verify_session(dashboard_id=dashboard_id):
        raise RuntimeError("登录成功但无法读取目标 Dashboard JSON API")
    return client


def run_scrape_with_filters(
    config_path: str = DEFAULT_CONFIG_PATH,
    filters: dict[str, Any] | None = None,
    *,
    persist: bool | None = None,
    dashboard_url: str | None = None,
    dashboard_id: int | None = None,
    widget_index: int | None = None,
    target_columns: list[str] | None = None,
    filename_prefix: str | None = None,
    runtime_config: Mapping[str, Any] | None = None,
) -> tuple[Any, Path | None]:
    """执行抓取，返回 (DataFrame, 保存路径)。

    可通过 dashboard_url / dashboard_id / widget_index / target_columns 覆盖默认配置，
    以便抓取 BI 平台上的其他仪表盘内容。target_columns 传 ["*"] 表示全部列。
    """
    import pandas as pd

    config = get_effective_config(config_path, filters, runtime_config)
    if dashboard_url:
        config["dashboard_url"] = dashboard_url
        config = merge_config_from_url(config)
        if filters:
            # 显式 filters 覆盖同名项，但保留 URL 解析出的其余筛选
            config["filters"] = {**config.get("filters", {}), **filters}

    if dashboard_id is not None:
        config["dashboard_id"] = dashboard_id

    cols = target_columns if target_columns is not None else config.get("target_columns", DEFAULT_TARGET_COLUMNS)
    w_index = config.get("widget_index", 0) if widget_index is None else widget_index
    output_cfg = config.get("output", {})

    client = create_client(config)
    df = scrape_dashboard(
        client=client,
        dashboard_id=config["dashboard_id"],
        filters=config.get("filters", {}),
        target_columns=cols,
        widget_index=w_index,
    )

    if df.empty:
        return df, None

    should_persist = persist if persist is not None else output_cfg.get("persist_on_scrape", False)
    if not should_persist:
        return df, None

    prefix = filename_prefix or output_cfg.get("filename_prefix", "satori_bi")
    path = save_dataframe(
        df,
        output_dir=output_cfg.get("dir", "./data"),
        filename_prefix=prefix,
        fmt=output_cfg.get("format", "csv"),
        date_subdir=_extract_date_subdir(config.get("filters", {}), output_cfg),
        group_by_date=output_cfg.get("group_by_date", False),
        group_by_run=output_cfg.get("group_by_run", False),
        run_action="爬取",
        run_meta={
            "source": "satori_bi",
            "dashboard_id": config.get("dashboard_id"),
            "widget_index": w_index,
            "filters": config.get("filters", {}),
            "rows": len(df),
        },
    )
    return df, path


def inspect_dashboard(
    config_path: str = DEFAULT_CONFIG_PATH,
    *,
    dashboard_url: str | None = None,
    dashboard_id: int | None = None,
    runtime_config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """登录 BI，返回仪表盘名称与可抓取的 widget 列表。"""
    config = get_effective_config(config_path, runtime_config=runtime_config)
    if dashboard_url:
        config["dashboard_url"] = dashboard_url
        config = merge_config_from_url(config)
    if dashboard_id is not None:
        config["dashboard_id"] = int(dashboard_id)

    dash_id = config.get("dashboard_id")
    if not dash_id:
        raise ValueError("缺少 dashboard_id，请提供仪表盘 URL 或 ID")

    client = create_client(config)
    dashboard = client.get_dashboard(int(dash_id))
    widgets = find_table_widgets(dashboard)
    return {
        "dashboard_id": int(dash_id),
        "group_id": config.get("group_id"),
        "name": dashboard.get("name") or f"dashboard_{dash_id}",
        "widgets": [
            {
                "index": i,
                "id": w.get("id"),
                "name": w.get("name"),
                "query_id": w.get("query_id"),
                "viz_type": w.get("viz_type"),
            }
            for i, w in enumerate(widgets)
        ],
    }


def list_dashboard_group_items(
    config_path: str = DEFAULT_CONFIG_PATH,
    group_id: int | None = None,
    runtime_config: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """列出仪表盘组内的仪表盘（若 API 返回结构可用）。"""
    config = get_effective_config(config_path, runtime_config=runtime_config)
    gid = group_id if group_id is not None else config.get("group_id")
    if not gid:
        return []
    client = create_client(config)
    detail = client.get_dashboard_group(int(gid))
    items: list[dict[str, Any]] = []
    # 兼容多种返回结构
    candidates = []
    if isinstance(detail, dict):
        for key in ("dashboards", "dashboard_list", "children", "items", "data"):
            val = detail.get(key)
            if isinstance(val, list):
                candidates = val
                break
            if isinstance(val, dict) and isinstance(val.get("dashboards"), list):
                candidates = val["dashboards"]
                break
    for item in candidates:
        if not isinstance(item, dict):
            continue
        did = item.get("id") or item.get("dashboard_id")
        if did is None:
            continue
        items.append(
            {
                "id": int(did),
                "name": item.get("name") or item.get("title") or f"dashboard_{did}",
                "group_id": int(gid),
            }
        )
    return items


def get_saved_bi_sources(config: dict[str, Any] | None = None, config_path: str = DEFAULT_CONFIG_PATH) -> list[dict[str, str]]:
    cfg = config or load_config(config_path)
    sources = cfg.get("saved_bi_sources") or []
    out: list[dict[str, str]] = []
    for item in sources:
        if isinstance(item, dict) and item.get("url"):
            out.append(
                {
                    "label": str(item.get("label") or item.get("name") or "未命名"),
                    "url": str(item["url"]),
                }
            )
    # 当前默认 dashboard_url 也加入列表头部
    default_url = cfg.get("dashboard_url")
    if default_url and not any(s["url"] == default_url for s in out):
        out.insert(0, {"label": "默认仪表盘", "url": str(default_url)})
    return out


def save_bi_source(
    config_path: str,
    *,
    label: str,
    url: str,
) -> list[dict[str, str]]:
    config = load_config(config_path)
    sources = list(config.get("saved_bi_sources") or [])
    sources = [s for s in sources if not (isinstance(s, dict) and s.get("url") == url)]
    sources.append({"label": label or "未命名", "url": url})
    config["saved_bi_sources"] = sources
    save_config(config, config_path)
    return get_saved_bi_sources(config)


def delete_bi_source(config_path: str, *, url: str) -> list[dict[str, str]]:
    """从 saved_bi_sources 删除一条；不会改写 config 里的默认 dashboard_url。"""
    config = load_config(config_path)
    url = (url or "").strip()
    sources = list(config.get("saved_bi_sources") or [])
    next_sources = [
        s for s in sources if not (isinstance(s, dict) and str(s.get("url") or "").strip() == url)
    ]
    if len(next_sources) == len(sources):
        # 可能只是列表里注入的「默认仪表盘」，未写入 saved_bi_sources
        default_url = str(config.get("dashboard_url") or "").strip()
        if url and url == default_url:
            raise ValueError("这是配置中的默认仪表盘地址，请在「常用地址」里另存一条后再删，或直接改 config.yaml")
        raise ValueError("未找到该常用地址")
    config["saved_bi_sources"] = next_sources
    save_config(config, config_path)
    return get_saved_bi_sources(config)


def list_output_files(config_path: str = DEFAULT_CONFIG_PATH, limit: int = 20) -> list[Path]:
    config = load_config(config_path)
    output_cfg = config.get("output", {})
    return list_data_files(
        output_cfg.get("dir", "./data"),
        filename_prefix=output_cfg.get("filename_prefix", "satori_bi"),
        limit=limit,
    )


def remove_output_file(file_path: Path | str) -> bool:
    return delete_output_file(file_path)


def remove_output_files(file_paths: list[Path | str]) -> int:
    return delete_output_files(file_paths)


def remove_files_in_date_folder(config_path: str, date_folder: str) -> int:
    config = load_config(config_path)
    output_dir = config.get("output", {}).get("dir", "./data")
    return delete_files_by_date(output_dir, date_folder)


def remove_all_files(config_path: str = DEFAULT_CONFIG_PATH) -> int:
    config = load_config(config_path)
    output_cfg = config.get("output", {})
    return delete_all_output_files(
        output_cfg.get("dir", "./data"),
        filename_prefix=output_cfg.get("filename_prefix", "satori_bi"),
    )


def read_filters_from_config(config: dict[str, Any]) -> dict[str, Any]:
    config = merge_config_from_url(config)
    filters = config.get("filters", {})
    daterange = _resolve_daterange(filters.get("daterange", {}))

    if isinstance(daterange, dict):
        start = daterange.get("start")
        end = daterange.get("end")
    else:
        today = date.today()
        start = end = today.strftime("%Y-%m-%d")

    return {
        "appcodes": filters.get("appcode", APPCODE_OPTIONS),
        "copyright": filters.get("copyright", ["ALL"]),
        "cycle": filters.get("cycle", "累计"),
        "start_date": datetime.strptime(start, "%Y-%m-%d").date() if start else date.today(),
        "end_date": datetime.strptime(end, "%Y-%m-%d").date() if end else date.today(),
    }
