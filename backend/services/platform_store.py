"""平台业务配置 / 状态：MySQL 文档表。

约定：
- 本地 data/ 仅留痕（CSV / 推送正文 / agent events）
- API Key / MYSQL_* 永不落库（.env）
- 其余业务配置与可恢复状态走 pf_documents / ag_runs
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from backend.db import ensure_schema, execute, fetchall, fetchone
from backend.paths import PROJECT_ROOT

logger = logging.getLogger(__name__)

DOC_SATORI = "tools.satori"
DOC_FEISHU = "tools.feishu"
DOC_ASSIGNMENT = "automation.assignment"
DOC_NATIVE_GROUPS = "automation.native_groups"

_SECRET_TOP = {"email", "password", "session_cookie", "base_url"}
_SECRET_FEISHU = {"app_id", "app_secret"}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_payload(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def get_document(doc_key: str) -> dict[str, Any]:
    ensure_schema()
    try:
        row = fetchone("SELECT payload FROM pf_documents WHERE doc_key = %s", (doc_key,))
    except Exception:  # noqa: BLE001
        logger.exception("get_document failed key=%s", doc_key)
        return {}
    if not row:
        return {}
    return _parse_payload(row.get("payload"))


def put_document(doc_key: str, payload: dict[str, Any], *, note: str | None = None) -> dict[str, Any]:
    ensure_schema()
    body = json.dumps(payload or {}, ensure_ascii=False, default=str)
    now = _now()
    execute(
        """
        INSERT INTO pf_documents (doc_key, payload, updated_at, note)
        VALUES (%s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE payload=VALUES(payload), updated_at=VALUES(updated_at),
          note=COALESCE(VALUES(note), note)
        """,
        (doc_key, body, now, note),
    )
    return payload or {}


def merge_document(doc_key: str, patch: dict[str, Any], *, note: str | None = None) -> dict[str, Any]:
    current = dict(get_document(doc_key))
    current.update(patch or {})
    return put_document(doc_key, current, note=note)


def _strip_secrets_from_root(config: dict[str, Any]) -> dict[str, Any]:
    """从根配置抽出可落库业务字段（去掉密钥）。"""
    out: dict[str, Any] = {}
    for key, value in (config or {}).items():
        if key in _SECRET_TOP:
            continue
        if key == "feishu" and isinstance(value, dict):
            feishu = {fk: fv for fk, fv in value.items() if fk not in _SECRET_FEISHU}
            out["feishu"] = feishu
            continue
        out[key] = value
    return out


def split_root_config(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """拆成各文档块。"""
    cfg = config or {}
    feishu = dict(cfg.get("feishu") or {})
    for k in list(feishu.keys()):
        if k in _SECRET_FEISHU:
            feishu.pop(k, None)
    satori: dict[str, Any] = {}
    for key in (
        "dashboard_url",
        "dashboard_id",
        "dashboard_group_id",
        "widget_index",
        "target_columns",
        "filters",
        "schedule",
        "output",
        "saved_bi_sources",
    ):
        if key in cfg:
            satori[key] = cfg[key]
    assignment = dict(cfg.get("assignment") or {})
    return {
        DOC_SATORI: satori,
        DOC_FEISHU: feishu,
        DOC_ASSIGNMENT: assignment,
    }


def apply_docs_to_config(config: dict[str, Any]) -> dict[str, Any]:
    """把 MySQL 文档覆盖进配置（不覆盖密钥字段）。"""
    merged = dict(config or {})
    satori = get_document(DOC_SATORI)
    for key, value in satori.items():
        if key in _SECRET_TOP:
            continue
        merged[key] = value
    feishu_doc = get_document(DOC_FEISHU)
    if feishu_doc:
        feishu = dict(merged.get("feishu") or {})
        for key, value in feishu_doc.items():
            if key in _SECRET_FEISHU:
                continue
            feishu[key] = value
        merged["feishu"] = feishu
    assignment_doc = get_document(DOC_ASSIGNMENT)
    if assignment_doc:
        merged["assignment"] = assignment_doc
    return merged


def persist_root_business(config: dict[str, Any]) -> None:
    """把根配置里的业务块写入 MySQL（不写密钥）。"""
    parts = split_root_config(config)
    put_document(DOC_SATORI, parts[DOC_SATORI], note="satori business")
    put_document(DOC_FEISHU, parts[DOC_FEISHU], note="feishu business")
    put_document(DOC_ASSIGNMENT, parts[DOC_ASSIGNMENT], note="assignment business")


_MIGRATED = False


def migrate_yaml_once(config_path: str | Path | None = None) -> bool:
    """首次：若对应文档为空，从 config.yaml / native yaml 灌入 MySQL。"""
    global _MIGRATED
    if _MIGRATED:
        return False
    _MIGRATED = True
    ensure_schema()
    path = Path(config_path or (PROJECT_ROOT / "config.yaml"))
    migrated = False
    try:
        if path.exists():
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            parts = split_root_config(raw)
            if not get_document(DOC_SATORI) and parts[DOC_SATORI]:
                put_document(DOC_SATORI, parts[DOC_SATORI], note="seed satori")
                migrated = True
            if not get_document(DOC_FEISHU) and parts[DOC_FEISHU]:
                put_document(DOC_FEISHU, parts[DOC_FEISHU], note="seed feishu")
                migrated = True
            if not get_document(DOC_ASSIGNMENT) and parts[DOC_ASSIGNMENT]:
                put_document(DOC_ASSIGNMENT, parts[DOC_ASSIGNMENT], note="seed assignment")
                migrated = True
            if migrated:
                logger.info("migrated config.yaml business sections into MySQL")
    except Exception:  # noqa: BLE001
        logger.exception("migrate config.yaml failed")

    native_path = PROJECT_ROOT / "config" / "native_optimizer_groups_2026-08-14.yaml"
    try:
        if native_path.exists() and not get_document(DOC_NATIVE_GROUPS):
            raw = yaml.safe_load(native_path.read_text(encoding="utf-8")) or {}
            put_document(DOC_NATIVE_GROUPS, raw, note="native groups seed")
            migrated = True
            logger.info("migrated native groups yaml into MySQL")
    except Exception:  # noqa: BLE001
        logger.exception("migrate native groups failed")
    return migrated


# ── Agent runs ──────────────────────────────────────────────


def save_agent_run(run: dict[str, Any], *, messages: list[Any] | None = None) -> None:
    ensure_schema()
    run_id = str(run.get("id") or "").strip()
    if not run_id:
        return
    public = {k: v for k, v in run.items() if not str(k).startswith("_")}
    now = _now()
    messages_blob = None
    if messages is not None:
        from backend.plugins.agent_orchestrator.message_codec import dumps_messages

        messages_blob = dumps_messages(messages)
    execute(
        """
        INSERT INTO ag_runs (id, status, message, payload, messages_json, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
          status=VALUES(status), message=VALUES(message), payload=VALUES(payload),
          messages_json=COALESCE(VALUES(messages_json), messages_json),
          updated_at=VALUES(updated_at)
        """,
        (
            run_id,
            str(run.get("status") or ""),
            str(run.get("message") or "")[:512] or None,
            json.dumps(public, ensure_ascii=False, default=str),
            messages_blob,
            now,
            now,
        ),
    )


def load_agent_run(run_id: str) -> dict[str, Any] | None:
    ensure_schema()
    row = fetchone("SELECT payload, messages_json FROM ag_runs WHERE id = %s", (run_id,))
    if not row:
        return None
    data = _parse_payload(row.get("payload"))
    if not data:
        return None
    data["_messages"] = row.get("messages_json")
    return data


def list_agent_runs(*, limit: int = 50) -> list[dict[str, Any]]:
    ensure_schema()
    rows = fetchall(
        "SELECT payload, messages_json FROM ag_runs ORDER BY updated_at DESC LIMIT %s",
        (max(1, min(200, int(limit))),),
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        data = _parse_payload(row.get("payload"))
        if data.get("id"):
            data["_messages"] = row.get("messages_json")
            out.append(data)
    return out
