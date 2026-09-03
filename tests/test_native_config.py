from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from backend.assignment_agent.native_config import load_native_optimizer_config


ROOT = Path(__file__).resolve().parents[1]


class NativeOptimizerConfigTest(unittest.TestCase):
    def test_loads_confirmed_snapshot(self) -> None:
        config = load_native_optimizer_config(
            ROOT / "config/native_optimizer_groups_2026-08-14.yaml"
        )

        self.assertEqual(config.snapshot_date.isoformat(), "2026-08-14")
        self.assertEqual(len(config.groups["一组"]), 7)
        self.assertEqual(config.groups["二组"], ("陈紫君", "孙梦娟"))
        self.assertEqual(config.groups["三组"], ("孙学伟", "唐雪婷", "余浩森"))
        self.assertEqual(len(config.optimizer_rules()), 12)

    def test_rejects_duplicate_or_unknown_alias_owner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "groups.yaml"
            path.write_text(
                """snapshot_date: '2026-08-14'\nsource: test\ngroups:\n  一组: [甲]\n  二组: [甲]\n  三组: [丙]\naliases: {}\n""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "重复归组"):
                load_native_optimizer_config(path)

            path.write_text(
                """snapshot_date: '2026-08-14'\nsource: test\ngroups:\n  一组: [甲]\n  二组: [乙]\n  三组: [丙]\naliases:\n  A: 丁\n""",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "未归组人员"):
                load_native_optimizer_config(path)


if __name__ == "__main__":
    unittest.main()
