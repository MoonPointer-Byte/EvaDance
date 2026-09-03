"""将端原生 Satori 原始表格标准化为分配所需的收入与剧目消耗。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from numbers import Integral, Real
from typing import Any

import pandas as pd


GROUPS = ("一组", "二组", "三组")


@dataclass(frozen=True)
class OptimizerRule:
    name: str
    group: str


@dataclass(frozen=True)
class NativeDataAnomaly:
    code: str
    row_number: int
    message: str
    key: str | None = None


@dataclass(frozen=True)
class NativeAllocationSourceData:
    revenues: dict[str, Decimal]
    spend_by_drama_id: dict[str, Decimal]
    drama_names: dict[str, str]
    anomalies: tuple[NativeDataAnomaly, ...]


def _text(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def normalize_drama_id(value: Any) -> str:
    """统一 BI/飞书中的数值型 ID，避免 ``23967`` 与 ``23967.0`` 失配。"""
    if value is None or pd.isna(value):
        return ""
    if isinstance(value, Integral) and not isinstance(value, bool):
        return str(int(value))
    if isinstance(value, Real) and not isinstance(value, bool):
        numeric = float(value)
        if numeric.is_integer():
            return str(int(numeric))
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def _amount(value: Any, *, row_number: int, column: str) -> Decimal:
    text = _text(value)
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"第 {row_number} 行 {column}不是合法非负数") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"第 {row_number} 行 {column}不是合法非负数")
    return amount


def _validate_rules(rules: list[OptimizerRule]) -> None:
    if not rules:
        raise ValueError("优化师分组配置不得为空")
    for rule in rules:
        if not rule.name.strip():
            raise ValueError("优化师名称不得为空")
        if rule.group not in GROUPS:
            raise ValueError(f"未知分组: {rule.group}")


def aggregate_native_source_data(
    revenue_df: pd.DataFrame,
    cumulative_df: pd.DataFrame,
    optimizer_rules: list[OptimizerRule],
) -> NativeAllocationSourceData:
    """精确聚合收入与 spend；规则列表顺序即多优化师命中时的优先级。"""
    _validate_rules(optimizer_rules)
    revenue_required = {"campaign_name", "首日收入"}
    cumulative_required = {"drama_id", "消耗"}
    missing_revenue = sorted(revenue_required - set(revenue_df.columns))
    missing_cumulative = sorted(cumulative_required - set(cumulative_df.columns))
    if missing_revenue:
        raise ValueError(f"收入数据缺少列: {', '.join(missing_revenue)}")
    if missing_cumulative:
        raise ValueError(f"累计数据缺少列: {', '.join(missing_cumulative)}")

    revenues = {group: Decimal("0") for group in GROUPS}
    spend_by_drama_id: dict[str, Decimal] = {}
    drama_names: dict[str, str] = {}
    anomalies: list[NativeDataAnomaly] = []

    for offset, (_, row) in enumerate(revenue_df.iterrows(), start=2):
        if _text(row.get("统计周期")).lower() == "total":
            continue
        campaign = _text(row.get("campaign_name"))
        if not campaign:
            anomalies.append(NativeDataAnomaly("MISSING_CAMPAIGN_NAME", offset, "缺少 campaign_name"))
            continue
        matches = [rule for rule in optimizer_rules if rule.name in campaign]
        if not matches:
            anomalies.append(
                NativeDataAnomaly("UNMATCHED_OPTIMIZER", offset, "campaign_name 未匹配已配置优化师")
            )
            continue
        selected = matches[0]
        if len(matches) > 1:
            anomalies.append(
                NativeDataAnomaly(
                    "MULTIPLE_OPTIMIZERS",
                    offset,
                    f"campaign_name 同时命中 {'/'.join(rule.name for rule in matches)}，归属 {selected.name}",
                )
            )
        revenues[selected.group] += _amount(row.get("首日收入"), row_number=offset, column="首日收入")

    for offset, (_, row) in enumerate(cumulative_df.iterrows(), start=2):
        if _text(row.get("统计周期")).lower() == "total":
            continue
        drama_id = normalize_drama_id(row.get("drama_id"))
        if not drama_id:
            anomalies.append(NativeDataAnomaly("MISSING_DRAMA_ID", offset, "累计数据缺少 drama_id"))
            continue
        spend = _amount(row.get("消耗"), row_number=offset, column="消耗")
        spend_by_drama_id[drama_id] = spend_by_drama_id.get(drama_id, Decimal("0")) + spend
        drama_name = _text(row.get("cn_title"))
        if drama_name and drama_id not in drama_names:
            drama_names[drama_id] = drama_name

    return NativeAllocationSourceData(
        revenues=revenues,
        spend_by_drama_id=dict(sorted(spend_by_drama_id.items())),
        drama_names=drama_names,
        anomalies=tuple(anomalies),
    )
