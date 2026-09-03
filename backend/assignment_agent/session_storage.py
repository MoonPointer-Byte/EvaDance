"""分配会话存储：data 下仅保留 {日期}_第N次分配/ 及必要文件。"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from backend.integrations.feishu_scraper.settings import load_config

from .criteria import get_assignment_criteria

DEFAULT_DATA_ROOT = "./data"
SESSION_DIR_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2})_第(\d+)次分配$")

BI_FILENAME = "bi数据.csv"
FEISHU_FILENAME = "feishu数据.csv"
RULES_FILENAME = "分配规则.csv"
RECORD_FILENAME = "记录信息.csv"

RULES_COLUMNS = [
    "区块",
    "项目",
    "内容",
    "record_id",
    "剧目",
    "组",
    "组成员",
    "建议优化师",
    "飞书优化师展示",
    "分配原因",
    "规则",
    "公式",
    "组收入占比",
    "组消耗",
    "组ROAS",
    "组收入",
]

RECORD_COLUMNS = [
    "写入时间",
    "record_id",
    "剧目",
    "字段",
    "写入值",
    "操作",
    "说明",
    "整条状态",
]


def _parse_reference_date(value: date | str | None) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        return date.fromisoformat(value.strip()[:10])
    return date.today()


def get_data_root(assignment_cfg: dict[str, Any] | None = None) -> Path:
    cfg = assignment_cfg or {}
    root = cfg.get("data_dir") or cfg.get("rules_dir") or DEFAULT_DATA_ROOT
    return Path(root)


def next_daily_run_index(data_root: Path, ref: date) -> int:
    if not data_root.exists():
        return 1
    max_no = 0
    date_prefix = ref.isoformat()
    for child in data_root.iterdir():
        if not child.is_dir():
            continue
        match = SESSION_DIR_PATTERN.match(child.name)
        if match and match.group(1) == date_prefix:
            max_no = max(max_no, int(match.group(2)))
    return max_no + 1


def create_session_dir(
    assignment_cfg: dict[str, Any] | None = None,
    *,
    assignment_date: date | str | None = None,
) -> tuple[Path, int, str]:
    """创建 data/{YYYY-MM-DD}_第{N}次分配/ 目录。"""
    ref = _parse_reference_date(assignment_date)
    root = get_data_root(assignment_cfg)
    root.mkdir(parents=True, exist_ok=True)
    run_no = next_daily_run_index(root, ref)
    folder_name = f"{ref.isoformat()}_第{run_no}次分配"
    session_dir = root / folder_name
    session_dir.mkdir(parents=True, exist_ok=True)
    return session_dir, run_no, folder_name


def compute_assignment_fingerprint(payload: dict[str, Any]) -> str:
    stable = {
        "strategy": payload.get("strategy"),
        "bi_period": payload.get("bi_period"),
        "feishu_filter": payload.get("feishu_filter"),
        "assignment_config": payload.get("assignment_config"),
        "candidate_record_ids": sorted(payload.get("candidate_record_ids") or []),
        "group_revenue": payload.get("group_revenue"),
        "optimizer_weights": payload.get("optimizer_weights"),
    }
    text = json.dumps(stable, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _empty_rules_row() -> dict[str, str]:
    return {col: "" for col in RULES_COLUMNS}


def _join_members(members: list[Any] | None) -> str:
    if not members:
        return ""
    return "、".join(str(m) for m in members)


def _build_rules_payload(
    result: dict[str, Any],
    *,
    bi_period: dict[str, str] | None,
    assignment_cfg: dict[str, Any],
    assignment_date: str | None,
    run_no: int,
    folder_name: str,
    session_dir: Path,
) -> dict[str, Any]:
    group_revenue = result.get("group_revenue") or {}
    optimizer_weights = result.get("optimizer_weights") or {}
    criteria = get_assignment_criteria()
    proposals = result.get("proposals", [])

    payload: dict[str, Any] = {
        "session_folder": folder_name,
        "run_no": run_no,
        "assignment_date": _parse_reference_date(assignment_date).isoformat(),
        "timestamp": datetime.now().isoformat(),
        "archive_label": f"{_parse_reference_date(assignment_date).isoformat()} 第{run_no}次分配",
        "rule": optimizer_weights.get("rule") or group_revenue.get("rule", "收入占比分配"),
        "formula": optimizer_weights.get("formula") or group_revenue.get("formula", ""),
        "bi_period": bi_period or {},
        "feishu_filter": result.get("feishu_filter"),
        "strategy": result.get("strategy"),
        "assignment_config": {
            "strategy": result.get("strategy") or assignment_cfg.get("strategy"),
            "groups": assignment_cfg.get("groups"),
            "excluded_optimizers": assignment_cfg.get("excluded_optimizers"),
            "revenue_mode": assignment_cfg.get("revenue_mode"),
            "optimizer_mappings": assignment_cfg.get("optimizer_mappings"),
            "language_field": assignment_cfg.get("language_field"),
        },
        "criteria_snapshot": {
            "title": criteria.get("title"),
            "version": criteria.get("version"),
            "core_rule": criteria.get("core_rule"),
        },
        "group_revenue": group_revenue,
        "optimizer_weights": optimizer_weights,
        "group_quotas": result.get("group_quotas", []),
        "optimizer_quotas": result.get("optimizer_quotas", []),
        "proposals": proposals,
        "skipped": result.get("skipped", []),
        "summary": result.get("summary", ""),
        "optimizer_to_group": result.get("optimizer_to_group", {}),
        "candidate_record_ids": result.get("candidate_record_ids", []),
        "storage_path": str(session_dir),
        "files": {
            "rules": RULES_FILENAME,
            "record": RECORD_FILENAME,
            "bi": BI_FILENAME,
            "feishu": FEISHU_FILENAME,
        },
    }
    payload["input_fingerprint"] = compute_assignment_fingerprint(payload)
    payload["reproducible_note"] = "相同 input_fingerprint 下，candidate 排序与 tie-break 固定，多次分配结果应一致。"
    return payload


def _meta_items(payload: dict[str, Any]) -> list[tuple[str, str]]:
    bi_period = payload.get("bi_period") or {}
    feishu_filter = payload.get("feishu_filter") or {}
    items = [
        ("会话文件夹", payload.get("session_folder", "")),
        ("分配日期", payload.get("assignment_date", "")),
        ("分析时间", payload.get("timestamp", "")),
        ("策略", payload.get("strategy", "")),
        ("规则", payload.get("rule", "")),
        ("公式", payload.get("formula", "")),
        ("BI周期", f"{bi_period.get('start', '')} ~ {bi_period.get('end', '')}"),
        ("飞书筛选", feishu_filter.get("summary") or ""),
        ("分配摘要", payload.get("summary", "")),
        ("输入指纹", payload.get("input_fingerprint", "")),
        ("可复现说明", payload.get("reproducible_note", "")),
    ]
    group_revenue = payload.get("group_revenue") or {}
    if group_revenue.get("summary"):
        items.append(("组收入摘要", group_revenue["summary"]))
    return items


def rules_payload_to_rows(payload: dict[str, Any]) -> list[dict[str, str]]:
    """将分配结果转为 分配规则.csv 行。"""
    rows: list[dict[str, str]] = []
    rule = payload.get("rule", "")
    formula = payload.get("formula", "")

    for key, value in _meta_items(payload):
        row = _empty_rules_row()
        row["区块"] = "基本信息"
        row["项目"] = key
        row["内容"] = str(value)
        rows.append(row)

    for quota in payload.get("group_quotas") or []:
        row = _empty_rules_row()
        row["区块"] = "组配额"
        row["项目"] = str(quota.get("group", ""))
        row["内容"] = (
            f"收入占比 {quota.get('share_percent', '')}% · "
            f"目标配额 {quota.get('target_quota', '')} · "
            f"剩余 {quota.get('remaining_quota', '')}"
        )
        row["组"] = str(quota.get("group", ""))
        row["组成员"] = _join_members(quota.get("members"))
        row["组收入占比"] = str(quota.get("share_percent", ""))
        row["组消耗"] = str(quota.get("cost", ""))
        row["组ROAS"] = str(quota.get("roas_percent", ""))
        row["组收入"] = str(quota.get("revenue", ""))
        rows.append(row)

    for quota in payload.get("optimizer_quotas") or []:
        row = _empty_rules_row()
        row["区块"] = "优化师配额"
        row["项目"] = str(quota.get("optimizer", ""))
        row["内容"] = (
            f"权重 {quota.get('weight_percent', '')}% · "
            f"目标配额 {quota.get('target_quota', '')} · "
            f"剩余 {quota.get('remaining_quota', '')}"
        )
        row["建议优化师"] = str(quota.get("optimizer", ""))
        rows.append(row)

    for proposal in payload.get("proposals") or []:
        basis = proposal.get("basis") or {}
        row = _empty_rules_row()
        row["区块"] = "分配明细"
        row["record_id"] = str(proposal.get("record_id", ""))
        row["剧目"] = str(proposal.get("drama", ""))
        row["组"] = str(proposal.get("group", ""))
        row["组成员"] = _join_members(proposal.get("group_members"))
        row["建议优化师"] = str(proposal.get("suggested_optimizer", ""))
        row["飞书优化师展示"] = str(proposal.get("feishu_optimizer_display", ""))
        row["分配原因"] = str(proposal.get("reason", ""))
        row["规则"] = str(basis.get("rule") or rule)
        row["公式"] = str(basis.get("formula") or formula)
        row["组收入占比"] = str(basis.get("share_percent", ""))
        row["组消耗"] = str(basis.get("group_cost", ""))
        row["组ROAS"] = str(basis.get("group_roas_percent", ""))
        row["组收入"] = str(basis.get("group_revenue", ""))
        rows.append(row)

    return rows


def _write_csv(path: Path, rows: list[dict[str, str]], columns: list[str]) -> None:
    df = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)
    df.to_csv(path, index=False, encoding="utf-8-sig")


def _write_empty_record_file(path: Path) -> None:
    _write_csv(path, [], RECORD_COLUMNS)


def writeback_payload_to_rows(
    write_payload: dict[str, Any],
    *,
    proposals: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    """将飞书写入结果转为 记录信息.csv 行。"""
    timestamp = write_payload.get("timestamp") or datetime.now().isoformat()
    proposal_map = {p.get("record_id"): p for p in (proposals or [])}
    rows: list[dict[str, str]] = []

    summary_row = {col: "" for col in RECORD_COLUMNS}
    summary_row["写入时间"] = timestamp
    summary_row["record_id"] = "—"
    summary_row["字段"] = "汇总"
    summary_row["写入值"] = (
        f"成功 {write_payload.get('updated', 0)} 条，"
        f"跳过 {write_payload.get('skipped', 0)} 条，"
        f"失败 {len(write_payload.get('errors') or [])} 条"
    )
    summary_row["操作"] = "summary"
    summary_row["说明"] = f"分配日期 {write_payload.get('assignment_date', '')}"
    summary_row["整条状态"] = "—"
    rows.append(summary_row)

    for detail in write_payload.get("write_details") or []:
        record_id = str(detail.get("record_id", ""))
        proposal = proposal_map.get(record_id, {})
        drama = str(proposal.get("drama") or "")
        record_status = "跳过整条" if detail.get("skip") else "已处理"

        for field_detail in detail.get("field_details") or []:
            row = {col: "" for col in RECORD_COLUMNS}
            row["写入时间"] = timestamp
            row["record_id"] = record_id
            row["剧目"] = drama
            row["字段"] = str(field_detail.get("field", ""))
            row["写入值"] = str(field_detail.get("value", ""))
            row["操作"] = str(field_detail.get("action", ""))
            row["说明"] = str(field_detail.get("reason", ""))
            row["整条状态"] = record_status
            rows.append(row)

        if not detail.get("field_details"):
            row = {col: "" for col in RECORD_COLUMNS}
            row["写入时间"] = timestamp
            row["record_id"] = record_id
            row["剧目"] = drama
            row["操作"] = "skip_record" if detail.get("skip") else "none"
            row["说明"] = "无字段明细"
            row["整条状态"] = record_status
            rows.append(row)

    for err in write_payload.get("errors") or []:
        row = {col: "" for col in RECORD_COLUMNS}
        row["写入时间"] = timestamp
        row["record_id"] = str(err.get("record_id", ""))
        row["字段"] = "错误"
        row["写入值"] = str(err.get("error", ""))
        row["操作"] = "error"
        row["整条状态"] = "失败"
        rows.append(row)

    return rows


def _read_rules_meta(session_dir: Path) -> dict[str, Any]:
    """从 分配规则.csv 读取会话元信息。"""
    rules_path = session_dir / RULES_FILENAME
    legacy_json = session_dir / "分配规则.json"
    meta: dict[str, Any] = {}

    if rules_path.exists():
        try:
            df = pd.read_csv(rules_path, encoding="utf-8-sig")
            basic = df[df["区块"] == "基本信息"] if "区块" in df.columns else pd.DataFrame()
            mapping = dict(zip(basic["项目"], basic["内容"])) if not basic.empty else {}
            meta["archive_label"] = (
                f"{mapping.get('分配日期', '')} 第{_folder_run_no(session_dir.name)}次分配".strip()
            )
            meta["summary"] = mapping.get("分配摘要", "")
            meta["input_fingerprint"] = mapping.get("输入指纹", "")
            meta["strategy"] = mapping.get("策略", "")
        except (OSError, KeyError, ValueError):
            pass
    elif legacy_json.exists():
        try:
            with open(legacy_json, encoding="utf-8") as f:
                legacy = json.load(f)
            meta = {
                "archive_label": legacy.get("archive_label"),
                "summary": legacy.get("summary"),
                "input_fingerprint": legacy.get("input_fingerprint"),
                "strategy": legacy.get("strategy"),
            }
        except (json.JSONDecodeError, OSError):
            pass

    record_path = session_dir / RECORD_FILENAME
    if record_path.exists() and record_path.stat().st_size > 0:
        try:
            df = pd.read_csv(record_path, encoding="utf-8-sig")
            meta["writeback"] = {"rows": len(df)}
        except (OSError, ValueError):
            meta["writeback"] = {"rows": 0}
    elif legacy_json.exists():
        try:
            with open(legacy_json, encoding="utf-8") as f:
                legacy = json.load(f)
            if legacy.get("writeback"):
                meta["writeback"] = legacy["writeback"]
        except (json.JSONDecodeError, OSError):
            pass

    return meta


def _folder_run_no(folder_name: str) -> int:
    match = SESSION_DIR_PATTERN.match(folder_name)
    return int(match.group(2)) if match else 0


def _load_rules_proposals(session_dir: Path) -> list[dict[str, Any]]:
    rules_path = session_dir / RULES_FILENAME
    if not rules_path.exists():
        return []
    try:
        df = pd.read_csv(rules_path, encoding="utf-8-sig")
        detail = df[df["区块"] == "分配明细"] if "区块" in df.columns else pd.DataFrame()
        return detail.to_dict(orient="records")
    except (OSError, ValueError):
        return []


def save_assignment_session(
    bi_df: pd.DataFrame,
    feishu_df: pd.DataFrame,
    result: dict[str, Any],
    *,
    bi_period: dict[str, str] | None = None,
    assignment_cfg: dict[str, Any] | None = None,
    assignment_date: str | None = None,
    config_path: str = "config.yaml",
) -> dict[str, str]:
    """保存一次分配会话：分配规则.csv + 记录信息.csv + bi/feishu 数据。"""
    config = load_config(config_path)
    assignment_cfg = assignment_cfg or config.get("assignment", {})
    session_dir, run_no, folder_name = create_session_dir(
        assignment_cfg,
        assignment_date=assignment_date,
    )

    rules_payload = _build_rules_payload(
        result,
        bi_period=bi_period,
        assignment_cfg=assignment_cfg,
        assignment_date=assignment_date,
        run_no=run_no,
        folder_name=folder_name,
        session_dir=session_dir,
    )

    bi_path = session_dir / BI_FILENAME
    feishu_path = session_dir / FEISHU_FILENAME
    rules_path = session_dir / RULES_FILENAME
    record_path = session_dir / RECORD_FILENAME

    if not bi_df.empty:
        bi_df.to_csv(bi_path, index=False, encoding="utf-8-sig")
    else:
        bi_path.write_text("", encoding="utf-8")

    if not feishu_df.empty:
        feishu_df.to_csv(feishu_path, index=False, encoding="utf-8-sig")
    else:
        feishu_path.write_text("", encoding="utf-8")

    _write_csv(rules_path, rules_payload_to_rows(rules_payload), RULES_COLUMNS)
    _write_empty_record_file(record_path)

    return {
        "audit_json": str(rules_path),
        "audit_csv": str(rules_path),
        "audit_reasons_csv": "",
        "record_path": str(record_path),
        "bi_path": str(bi_path),
        "feishu_path": str(feishu_path),
        "archive_label": rules_payload["archive_label"],
        "archive_dir": str(session_dir),
        "session_folder": folder_name,
        "run_no": str(run_no),
        "input_fingerprint": rules_payload["input_fingerprint"],
    }


def append_writeback_to_session(session_dir: str | Path, write_payload: dict[str, Any]) -> str | None:
    """将飞书写入结果写入同一会话的 记录信息.csv。"""
    session_path = Path(session_dir)
    record_path = session_path / RECORD_FILENAME
    if not session_path.exists():
        return None

    proposals = _load_rules_proposals(session_path)
    rows = writeback_payload_to_rows(write_payload, proposals=proposals)
    _write_csv(record_path, rows, RECORD_COLUMNS)
    return str(record_path)


def list_assignment_sessions(data_root: str | None = None) -> list[dict[str, Any]]:
    """列出 data 下所有分配会话文件夹。"""
    root = Path(data_root or DEFAULT_DATA_ROOT)
    if not root.exists():
        return []

    sessions: list[dict[str, Any]] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name, reverse=True):
        if not child.is_dir():
            continue
        match = SESSION_DIR_PATTERN.match(child.name)
        if not match:
            continue
        files = sorted(
            [p for p in child.iterdir() if p.is_file()],
            key=lambda p: p.name,
        )
        meta = _read_rules_meta(child)
        run_no = int(match.group(2))
        sessions.append({
            "folder": child.name,
            "label": meta.get("archive_label") or child.name,
            "run_no": run_no,
            "assignment_date": match.group(1),
            "count": len(files),
            "files": [str(p) for p in files],
            "total_size_kb": sum(p.stat().st_size for p in files) // 1024 if files else 0,
            "meta": {
                "summary": meta.get("summary"),
                "input_fingerprint": meta.get("input_fingerprint"),
                "strategy": meta.get("strategy"),
                "writeback": meta.get("writeback"),
            },
        })
    sessions.sort(key=lambda x: (x.get("assignment_date", ""), x.get("run_no", 0)), reverse=True)
    return sessions


def delete_session_folder(data_root: str, folder_name: str) -> int:
    folder = Path(data_root) / folder_name
    if not folder.exists() or not folder.is_dir():
        return 0
    count = sum(1 for p in folder.iterdir() if p.is_file())
    shutil.rmtree(folder)
    return count
