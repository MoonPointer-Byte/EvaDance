"""BI 列映射单测（dashboard 135 赠金和消耗，不连网、不连库）。"""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from backend.plugins.tools_data_analysis.service import map_bi_row, _row_hash


class BiColumnMapTest(unittest.TestCase):
    def test_map_bonus_spend_headers(self):
        cols = [
            "统计周期",
            "rn",
            "总览",
            "消耗",
            "首日收入",
            "转化量",
            "现金消耗",
            "赠金消耗",
            "差异",
            "赠金消耗比例",
            "应补贴金额",
            "ROI0",
            "现金消耗ROI0",
            "未知列X",
        ]
        raw = {
            "统计周期": "2026-09-03",
            "rn": 2,
            "总览": "Total",
            "消耗": "89123.45",
            "首日收入": "72000.1",
            "转化量": "1000",
            "现金消耗": "80000",
            "赠金消耗": "9123.45",
            "差异": "12.3",
            "赠金消耗比例": "0.1023",
            "应补贴金额": "500",
            "ROI0": "0.81",
            "现金消耗ROI0": "0.90",
            "未知列X": "abc",
        }
        m = map_bi_row(raw, cols)
        self.assertEqual(m["stat_date"], date(2026, 9, 3))
        self.assertEqual(m["rn"], 2)
        self.assertEqual(m["overview"], "Total")
        self.assertEqual(m["spend"], Decimal("89123.45"))
        self.assertEqual(m["bonus_spend"], Decimal("9123.45"))
        self.assertEqual(m["cash_spend_roi0"], Decimal("0.90"))
        self.assertEqual(m["extra_json"], {"未知列X": "abc"})
        self.assertEqual(m["is_total_row"], 0)
        self.assertTrue(_row_hash(m))

    def test_total_row(self):
        cols = ["统计周期", "消耗"]
        m = map_bi_row({"统计周期": "Total", "消耗": "100"}, cols)
        self.assertEqual(m["is_total_row"], 1)
        self.assertIsNone(m["stat_date"])


if __name__ == "__main__":
    unittest.main()
