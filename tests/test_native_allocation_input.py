from __future__ import annotations

from decimal import Decimal
import unittest

import pandas as pd

from backend.assignment_agent.native_input import (
    OptimizerRule,
    aggregate_native_source_data,
    normalize_drama_id,
)


class NativeAllocationInputTest(unittest.TestCase):
    rules = [
        OptimizerRule("甲", "一组"),
        OptimizerRule("乙", "二组"),
        OptimizerRule("丙", "三组"),
    ]

    def test_aggregates_exact_decimals_and_reports_mapping_anomalies(self) -> None:
        revenue = pd.DataFrame(
            [
                {"统计周期": "week", "campaign_name": "甲-campaign", "首日收入": "0.1"},
                {"统计周期": "week", "campaign_name": "甲+乙", "首日收入": "0.2"},
                {"统计周期": "week", "campaign_name": "unknown", "首日收入": "99"},
                {"统计周期": "week", "campaign_name": "", "首日收入": "99"},
                {"统计周期": "Total", "campaign_name": "丙", "首日收入": "99"},
            ]
        )
        cumulative = pd.DataFrame(
            [
                {"统计周期": "all", "drama_id": "d2", "cn_title": "二", "消耗": "3.3"},
                {"统计周期": "all", "drama_id": "d1", "cn_title": "一", "消耗": "1.1"},
                {"统计周期": "all", "drama_id": "d1", "cn_title": "一", "消耗": "2.2"},
                {"统计周期": "all", "drama_id": "", "cn_title": "", "消耗": "9"},
            ]
        )

        result = aggregate_native_source_data(revenue, cumulative, self.rules)

        self.assertEqual(result.revenues, {"一组": Decimal("0.3"), "二组": Decimal("0"), "三组": Decimal("0")})
        self.assertEqual(result.spend_by_drama_id, {"d1": Decimal("3.3"), "d2": Decimal("3.3")})
        self.assertEqual(result.drama_names, {"d1": "一", "d2": "二"})
        self.assertEqual(
            [anomaly.code for anomaly in result.anomalies],
            ["MULTIPLE_OPTIMIZERS", "UNMATCHED_OPTIMIZER", "MISSING_CAMPAIGN_NAME", "MISSING_DRAMA_ID"],
        )

    def test_rejects_bad_config_columns_and_amounts(self) -> None:
        empty = pd.DataFrame()
        with self.assertRaisesRegex(ValueError, "优化师分组配置不得为空"):
            aggregate_native_source_data(empty, empty, [])
        with self.assertRaisesRegex(ValueError, "未知分组"):
            aggregate_native_source_data(empty, empty, [OptimizerRule("甲", "四组")])

        revenue = pd.DataFrame([{"campaign_name": "甲", "首日收入": "-1"}])
        cumulative = pd.DataFrame([{"drama_id": "d1", "消耗": "0"}])
        with self.assertRaisesRegex(ValueError, "首日收入不是合法非负数"):
            aggregate_native_source_data(revenue, cumulative, self.rules)

    def test_normalizes_numeric_drama_ids_without_changing_text_ids(self) -> None:
        self.assertEqual(normalize_drama_id(23967.0), "23967")
        self.assertEqual(normalize_drama_id("23967.0"), "23967")
        self.assertEqual(normalize_drama_id("A001"), "A001")


if __name__ == "__main__":
    unittest.main()
