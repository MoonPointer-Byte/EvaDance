"""端原生优化师静态分组配置。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from backend.paths import PROJECT_ROOT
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


def load_native_optimizer_config(path: str | Path | None = None) -> NativeOptimizerConfig:
    """优先读 MySQL；空则从 YAML 种子迁移后再读。"""
    if path is not None:
        file_path = Path(path)
        raw = yaml.safe_load(file_path.read_text(encoding="utf-8")) or {}
        return _parse_native_raw(raw)

    raw: dict[str, Any] = {}
    file_path = PROJECT_ROOT / "config" / "native_optimizer_groups_2026-08-14.yaml"
    try:
        from backend.services.platform_store import (
            DOC_NATIVE_GROUPS,
            get_document,
            migrate_yaml_once,
            put_document,
        )

        migrate_yaml_once()
        raw = get_document(DOC_NATIVE_GROUPS)
        if not raw and file_path.exists():
            seed = yaml.safe_load(file_path.read_text(encoding="utf-8")) or {}
            put_document(DOC_NATIVE_GROUPS, seed, note="native groups from yaml")
            raw = seed
    except Exception as exc:
        if file_path.exists():
            raw = yaml.safe_load(file_path.read_text(encoding="utf-8")) or {}
        if not raw:
            raise RuntimeError(f"无法加载端原生分组配置: {exc}") from exc

    return _parse_native_raw(raw)


def _parse_native_raw(raw: dict[str, Any]) -> NativeOptimizerConfig:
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


def save_native_optimizer_config(payload: dict[str, Any]) -> dict[str, Any]:
    """先校验再写入 MySQL。"""
    from backend.services.platform_store import DOC_NATIVE_GROUPS, put_document

    cfg = _parse_native_raw(payload)
    stored = {
        "snapshot_date": cfg.snapshot_date.isoformat(),
        "source": cfg.source,
        "groups": {k: list(v) for k, v in cfg.groups.items()},
        "aliases": dict(cfg.aliases),
    }
    put_document(DOC_NATIVE_GROUPS, stored, note="native groups update")
    return stored
