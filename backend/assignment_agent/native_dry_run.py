"""端原生数据与飞书记录的只读关联和 dry-run 报告。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from backend.integrations.feishu_scraper.scraper import flatten_field_value

from .native_config import NativeOptimizerConfig
from .native_input import GROUPS, NativeAllocationSourceData, normalize_drama_id


@dataclass(frozen=True)
class NativeFeishuMatch:
    record_id: str
    drama_id: str
    asset_code: str
    drama_name: str
    cumulative_spend: Decimal | None
    assigned_people_ids: tuple[str, ...]


@dataclass(frozen=True)
class NativeDryRunAnomaly:
    code: str
    message: str
    record_id: str | None = None
    drama_id: str | None = None


@dataclass(frozen=True)
class NativeDryRunReport:
    snapshot_date: str
    group_revenues: dict[str, Decimal]
    group_revenue_shares: dict[str, Decimal]
    matches: tuple[NativeFeishuMatch, ...]
    anomalies: tuple[NativeDryRunAnomaly, ...]


def _text(value: Any) -> str:
    flattened = flatten_field_value(value)
    if flattened is None:
        return ""
    if isinstance(flattened, float) and flattened.is_integer():
        return str(int(flattened))
    return str(flattened).strip()


def _person_ids(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(
        str(person.get("id") or "").strip()
        for person in value
        if isinstance(person, dict) and str(person.get("id") or "").strip()
    )


def _shares(revenues: dict[str, Decimal]) -> dict[str, Decimal]:
    total = sum((revenues[group] for group in GROUPS), Decimal("0"))
    if total == 0:
        return {group: Decimal("0") for group in GROUPS}
    return {group: revenues[group] / total for group in GROUPS}


def build_native_dry_run_report(
    source: NativeAllocationSourceData,
    feishu_records: list[dict[str, Any]],
    optimizer_config: NativeOptimizerConfig,
    *,
    drama_id_field: str = "drama_id",
    asset_code_field: str = "资产code",
    assignment_field: str = "分配组",
) -> NativeDryRunReport:
    """按 ``drama_id`` 精确关联；仅生成报告，不产生任何外部写操作。"""
    matches: list[NativeFeishuMatch] = []
    anomalies = [
        NativeDryRunAnomaly(item.code, item.message, drama_id=item.key)
        for item in source.anomalies
    ]
    seen_drama_ids: dict[str, str] = {}

    for record in feishu_records:
        record_id = str(record.get("record_id") or "").strip()
        fields = record.get("fields") or {}
        if not record_id:
            anomalies.append(NativeDryRunAnomaly("MISSING_RECORD_ID", "飞书记录缺少 record_id"))
            continue
        drama_id = normalize_drama_id(flatten_field_value(fields.get(drama_id_field)))
        if not drama_id:
            anomalies.append(
                NativeDryRunAnomaly("MISSING_FEISHU_DRAMA_ID", "飞书记录缺少 drama_id", record_id)
            )
            continue
        if drama_id in seen_drama_ids:
            anomalies.append(
                NativeDryRunAnomaly(
                    "DUPLICATE_FEISHU_DRAMA_ID",
                    f"drama_id 同时出现在记录 {seen_drama_ids[drama_id]} 和 {record_id}",
                    record_id,
                    drama_id,
                )
            )
        else:
            seen_drama_ids[drama_id] = record_id

        spend = source.spend_by_drama_id.get(drama_id)
        if spend is None:
            anomalies.append(
                NativeDryRunAnomaly(
                    "NO_SATORI_SPEND",
                    "飞书 drama_id 在 Satori 累计数据中无消耗记录",
                    record_id,
                    drama_id,
                )
            )
        matches.append(
            NativeFeishuMatch(
                record_id=record_id,
                drama_id=drama_id,
                asset_code=_text(fields.get(asset_code_field)),
                drama_name=source.drama_names.get(drama_id, ""),
                cumulative_spend=spend,
                assigned_people_ids=_person_ids(fields.get(assignment_field)),
            )
        )

    matches.sort(key=lambda item: (item.drama_id, item.record_id))
    return NativeDryRunReport(
        snapshot_date=optimizer_config.snapshot_date.isoformat(),
        group_revenues={group: source.revenues[group] for group in GROUPS},
        group_revenue_shares=_shares(source.revenues),
        matches=tuple(matches),
        anomalies=tuple(anomalies),
    )
