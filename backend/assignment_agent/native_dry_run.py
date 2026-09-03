"""端原生数据与飞书记录的只读关联和 dry-run 报告。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_FLOOR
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
    effective_spend: Decimal
    pool: str
    suggested_group: str | None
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
    proportional_quotas: dict[str, int]
    equal_quotas: dict[str, int]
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


def _proportional_quotas(total: int, revenues: dict[str, Decimal]) -> dict[str, int]:
    """按收入占比分配；余数按收入占比降序补齐，不使用最大余数法。"""
    quotas = {group: 0 for group in GROUPS}
    if total <= 0:
        return quotas

    zero_groups = [group for group in GROUPS if revenues[group] == 0]
    active_groups = [group for group in GROUPS if revenues[group] > 0]
    if total >= len(GROUPS) and zero_groups and active_groups:
        for group in zero_groups:
            quotas[group] = 1
        total -= len(zero_groups)

    allocation_groups = active_groups or list(GROUPS)
    allocation_total = sum((revenues[group] for group in allocation_groups), Decimal("0"))
    if allocation_total == 0:
        base, remainder = divmod(total, len(allocation_groups))
        for index, group in enumerate(allocation_groups):
            quotas[group] += base + (1 if index < remainder else 0)
        return quotas

    shares = {group: revenues[group] / allocation_total for group in allocation_groups}
    for group in allocation_groups:
        quotas[group] += int((Decimal(total) * shares[group]).to_integral_value(rounding=ROUND_FLOOR))
    remainder = total - sum(quotas.values())
    ranked = sorted(allocation_groups, key=lambda group: (-shares[group], GROUPS.index(group)))
    for index in range(remainder):
        quotas[ranked[index % len(ranked)]] += 1
    return quotas


def _equal_quotas(total: int, revenues: dict[str, Decimal]) -> dict[str, int]:
    """高消耗池三组均分；无法整除的余数分配给收入最低组。"""
    base, remainder = divmod(max(total, 0), len(GROUPS))
    quotas = {group: base for group in GROUPS}
    if remainder:
        lowest = min(GROUPS, key=lambda group: (revenues[group], -GROUPS.index(group)))
        quotas[lowest] += remainder
    return quotas


def _assign_groups(
    matches: list[NativeFeishuMatch],
    pool: str,
    quotas: dict[str, int],
) -> list[NativeFeishuMatch]:
    ordered_groups = [group for group in GROUPS for _ in range(quotas[group])]
    selected = sorted(
        (item for item in matches if item.pool == pool and not item.assigned_people_ids),
        key=lambda item: (item.asset_code, item.drama_id, item.record_id),
    )
    return [replace(item, suggested_group=group) for item, group in zip(selected, ordered_groups)]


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
                    "无历史投放数据；按消耗 0 进入比例池",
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
                effective_spend=spend if spend is not None else Decimal("0"),
                pool="equal" if spend is not None and spend >= Decimal("10000") else "proportional",
                suggested_group=None,
                assigned_people_ids=_person_ids(fields.get(assignment_field)),
            )
        )

    proportional_count = sum(
        item.pool == "proportional" and not item.assigned_people_ids for item in matches
    )
    equal_count = sum(item.pool == "equal" and not item.assigned_people_ids for item in matches)
    proportional_quotas = _proportional_quotas(proportional_count, source.revenues)
    equal_quotas = _equal_quotas(equal_count, source.revenues)
    assigned = [item for item in matches if item.assigned_people_ids]
    assigned.extend(_assign_groups(matches, "proportional", proportional_quotas))
    assigned.extend(_assign_groups(matches, "equal", equal_quotas))
    assigned.sort(key=lambda item: (item.asset_code, item.drama_id, item.record_id))
    return NativeDryRunReport(
        snapshot_date=optimizer_config.snapshot_date.isoformat(),
        group_revenues={group: source.revenues[group] for group in GROUPS},
        group_revenue_shares=_shares(source.revenues),
        proportional_quotas=proportional_quotas,
        equal_quotas=equal_quotas,
        matches=tuple(assigned),
        anomalies=tuple(anomalies),
    )
