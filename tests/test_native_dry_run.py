from __future__ import annotations

from datetime import date
from decimal import Decimal
import unittest

from backend.assignment_agent.native_config import NativeOptimizerConfig
from backend.assignment_agent.native_dry_run import build_native_dry_run_report
from backend.assignment_agent.native_input import NativeAllocationSourceData, NativeDataAnomaly


class NativeDryRunTest(unittest.TestCase):
    config = NativeOptimizerConfig(
        snapshot_date=date(2026, 8, 14),
        source="test",
        groups={"一组": ("甲",), "二组": ("乙",), "三组": ("丙",)},
        aliases={},
    )

    def test_links_by_drama_id_and_preserves_record_id(self) -> None:
        source = NativeAllocationSourceData(
            revenues={"一组": Decimal("20"), "二组": Decimal("10"), "三组": Decimal("10")},
            spend_by_drama_id={"123": Decimal("10000")},
            drama_names={"123": "剧一"},
            anomalies=(NativeDataAnomaly("UNMATCHED_OPTIMIZER", 2, "未匹配"),),
        )
        records = [
            {
                "record_id": "rec-b",
                "fields": {
                    "drama_id": [{"text": "123", "type": "text"}],
                    "资产code": "A001",
                    "分配组": [{"id": "ou_1", "name": "甲"}],
                },
            },
            {"record_id": "rec-a", "fields": {"drama_id": "999"}},
        ]

        report = build_native_dry_run_report(source, records, self.config)

        self.assertEqual(report.snapshot_date, "2026-08-14")
        self.assertEqual(report.group_revenue_shares["一组"], Decimal("0.5"))
        self.assertEqual([item.record_id for item in report.matches], ["rec-a", "rec-b"])
        by_id = {item.drama_id: item for item in report.matches}
        first = by_id["123"]
        self.assertEqual((first.drama_id, first.cumulative_spend), ("123", Decimal("10000")))
        self.assertEqual((first.pool, first.suggested_group), ("equal", "三组"))
        self.assertEqual(first.assigned_people_ids, ("ou_1",))
        second = by_id["999"]
        self.assertEqual((second.effective_spend, second.pool), (Decimal("0"), "proportional"))
        self.assertEqual(report.proportional_quotas, {"一组": 1, "二组": 0, "三组": 0})
        self.assertEqual(report.equal_quotas, {"一组": 0, "二组": 0, "三组": 1})
        self.assertEqual(
            [item.code for item in report.anomalies],
            ["UNMATCHED_OPTIMIZER", "NO_SATORI_SPEND"],
        )

    def test_reports_missing_and_duplicate_feishu_keys(self) -> None:
        source = NativeAllocationSourceData(
            revenues={"一组": Decimal("0"), "二组": Decimal("0"), "三组": Decimal("0")},
            spend_by_drama_id={"1": Decimal("0")},
            drama_names={},
            anomalies=(),
        )
        records = [
            {"record_id": "rec-1", "fields": {"drama_id": "1"}},
            {"record_id": "rec-2", "fields": {"drama_id": "1"}},
            {"record_id": "rec-3", "fields": {}},
            {"fields": {"drama_id": "2"}},
        ]

        report = build_native_dry_run_report(source, records, self.config)

        self.assertEqual(
            [item.code for item in report.anomalies],
            ["DUPLICATE_FEISHU_DRAMA_ID", "MISSING_FEISHU_DRAMA_ID", "MISSING_RECORD_ID"],
        )
        self.assertEqual(report.group_revenue_shares, {"一组": 0, "二组": 0, "三组": 0})

    def test_threshold_and_pool_quota_rules(self) -> None:
        source = NativeAllocationSourceData(
            revenues={"一组": Decimal("60"), "二组": Decimal("20"), "三组": Decimal("20")},
            spend_by_drama_id={
                "low": Decimal("9999.99"),
                "edge": Decimal("10000"),
                "high": Decimal("10000.01"),
            },
            drama_names={},
            anomalies=(),
        )
        records = [
            {"record_id": "rec-low", "fields": {"drama_id": "low"}},
            {"record_id": "rec-edge", "fields": {"drama_id": "edge"}},
            {"record_id": "rec-high", "fields": {"drama_id": "high"}},
            {"record_id": "rec-new", "fields": {"drama_id": "new"}},
        ]

        report = build_native_dry_run_report(source, records, self.config)
        by_id = {item.drama_id: item for item in report.matches}

        self.assertEqual(by_id["low"].pool, "proportional")
        self.assertEqual(by_id["new"].pool, "proportional")
        self.assertEqual(by_id["edge"].pool, "equal")
        self.assertEqual(by_id["high"].pool, "equal")
        self.assertEqual(report.proportional_quotas, {"一组": 2, "二组": 0, "三组": 0})
        self.assertEqual(report.equal_quotas, {"一组": 0, "二组": 0, "三组": 2})


if __name__ == "__main__":
    unittest.main()
