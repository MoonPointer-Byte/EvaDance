"""端原生优化师静态分组配置。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from .native_input import GROUPS, OptimizerRule


@dataclass(frozen=True)
class NativeOptimizerConfig:
    snapshot_date: date
    source: str
    groups: dict[str, tuple[str, ...]]
    aliases: dict[str, str]

    def optimizer_rules(self) -> list[OptimizerRule]:
        """生成按配置顺序匹配的名称规则，别名归属到其目标人员所在组。"""
        owner_group = {
            member: group
            for group, members in self.groups.items()
            for member in members
        }
        rules = [
            OptimizerRule(member, group)
            for group in GROUPS
            for member in self.groups[group]
        ]
        for alias, owner in self.aliases.items():
            rules.append(OptimizerRule(alias, owner_group[owner]))
        return rules


def _required_text(raw: dict[str, Any], key: str) -> str:
    value = str(raw.get(key) or "").strip()
    if not value:
        raise ValueError(f"端原生人员配置缺少 {key}")
    return value


def load_native_optimizer_config(path: str | Path) -> NativeOptimizerConfig:
    """读取并严格校验静态人员快照；配置不完整时失败关闭。"""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    snapshot_text = _required_text(raw, "snapshot_date")
    try:
        snapshot_date = date.fromisoformat(snapshot_text)
    except ValueError as exc:
        raise ValueError("snapshot_date 必须是 YYYY-MM-DD") from exc

    raw_groups = raw.get("groups")
    if not isinstance(raw_groups, dict) or set(raw_groups) != set(GROUPS):
        raise ValueError("groups 必须且只能包含一组、二组、三组")

    groups: dict[str, tuple[str, ...]] = {}
    seen: set[str] = set()
    for group in GROUPS:
        raw_members = raw_groups.get(group)
        if not isinstance(raw_members, list) or not raw_members:
            raise ValueError(f"{group}人员列表不得为空")
        members = tuple(str(member).strip() for member in raw_members)
        if any(not member for member in members):
            raise ValueError(f"{group}包含空人员名称")
        duplicate = next((member for member in members if member in seen), None)
        if duplicate:
            raise ValueError(f"人员重复归组: {duplicate}")
        if len(set(members)) != len(members):
            raise ValueError(f"{group}包含重复人员")
        seen.update(members)
        groups[group] = members

    raw_aliases = raw.get("aliases") or {}
    if not isinstance(raw_aliases, dict):
        raise ValueError("aliases 必须是别名到人员姓名的映射")
    aliases = {
        str(alias).strip(): str(owner).strip()
        for alias, owner in raw_aliases.items()
    }
    if any(not alias or not owner for alias, owner in aliases.items()):
        raise ValueError("aliases 不得包含空别名或空人员姓名")
    unknown = sorted({owner for owner in aliases.values() if owner not in seen})
    if unknown:
        raise ValueError(f"aliases 指向未归组人员: {', '.join(unknown)}")
    collisions = sorted(set(aliases) & seen)
    if collisions:
        raise ValueError(f"别名与人员姓名冲突: {', '.join(collisions)}")

    return NativeOptimizerConfig(
        snapshot_date=snapshot_date,
        source=_required_text(raw, "source"),
        groups=groups,
        aliases=aliases,
    )
