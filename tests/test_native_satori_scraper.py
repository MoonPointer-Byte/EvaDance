from __future__ import annotations

import unittest
from typing import Any

from backend.integrations.satori_scraper.native import (
    NATIVE_CUMULATIVE_COLUMNS,
    NATIVE_REVENUE_COLUMNS,
    scrape_native_allocation_data,
)


def _query_result(columns: list[str], row: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "query_result": {
            "data": {
                "columns": [{"name": column} for column in columns],
                "rows": [row or {column: column for column in columns}],
            }
        }
    }


class FakeSatoriClient:
    def __init__(self) -> None:
        self.calls: list[tuple[int, dict[str, Any]]] = []

    def get_dashboard(self, dashboard_id: int) -> dict[str, Any]:
        self.dashboard_id = dashboard_id
        return {
            "widgets": [
                {
                    "id": 1,
                    "name": "优化师数据",
                    "visualization": {"type": "LINE_CHART", "query": {"id": 101}},
                },
                {
                    "id": 2,
                    "name": "Table",
                    "visualization": {
                        "type": "TABLE",
                        "query": {
                            "id": 202,
                            "options": {
                                "parameters": [
                                    {"name": name}
                                    for name in (
                                        "DateRange", "appcode", "position", "类型", "分组依据"
                                    )
                                ]
                            },
                        },
                    },
                },
            ]
        }

    def get_page_parameters(self, dashboard_id: int) -> list[dict[str, Any]]:
        return [
            {
                "is_default": True,
                "parameters": {"from_default": "kept", "DateRange": "old"},
            }
        ]

    def fetch_widget_data(
        self, query_id: int, parameters: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        params = parameters or {}
        self.calls.append((query_id, params))
        if query_id == 101:
            return _query_result(["日期", "优化师", "消耗"])
        is_cumulative = params["DateRange"]["start"] == "2026-04-01"
        columns = NATIVE_CUMULATIVE_COLUMNS if is_cumulative else NATIVE_REVENUE_COLUMNS
        row = {column: "value" for column in columns}
        row["统计周期"] = str(params["DateRange"])
        return _query_result(list(columns), row)


class NativeSatoriScraperTest(unittest.TestCase):
    dashboard_url = (
        "https://satori-bi.example.com/dashboard_group/11/136"
        "?p_appcode=%5B%22NA0010%22%5D"
        "&p_position=%5B%22%E9%85%8D%E9%9F%B3%E5%89%A7%22%2C%22%E5%AD%97%E5%B9%95%E5%89%A7%22%5D"
        "&p_DateRange=d_last_week"
        "&p_%E7%B1%BB%E5%9E%8B=%5B%22AI%E5%89%A7%22%2C%22%E7%9C%9F%E4%BA%BA%E5%89%A7%22%5D"
    )

    def test_discovers_native_widget_and_preserves_dashboard_filters(self) -> None:
        client = FakeSatoriClient()

        result = scrape_native_allocation_data(
            client,  # type: ignore[arg-type]
            self.dashboard_url,
            revenue_start="2026-08-24",
            revenue_end="2026-08-30",
            cumulative_start="2026-04-01",
            cumulative_end="2026-09-02",
        )

        self.assertEqual(result.dashboard_id, 136)
        self.assertEqual(result.widget_index, 1)
        self.assertEqual(result.widget_name, "Table")
        self.assertEqual(result.query_id, 202)
        self.assertNotIn("cn_title", result.revenue.columns)
        self.assertIn("cn_title", result.cumulative.columns)
        self.assertEqual([query_id for query_id, _ in client.calls], [202, 202])
        for _, parameters in client.calls:
            self.assertEqual(parameters["appcode"], ["NA0010"])
            self.assertEqual(parameters["position"], ["配音剧", "字幕剧"])
            self.assertEqual(parameters["类型"], ["AI剧", "真人剧"])
            self.assertNotIn("from_default", parameters)
        self.assertEqual(
            client.calls[0][1]["DateRange"],
            {"start": "2026-08-24", "end": "2026-08-30"},
        )
        self.assertEqual(
            client.calls[1][1]["DateRange"],
            {"start": "2026-04-01", "end": "2026-09-02"},
        )
        self.assertEqual(client.calls[0][1]["分组依据"], ["campaign_name", "drama_id"])
        self.assertIn("cn_title", client.calls[1][1]["分组依据"])

    def test_rejects_invalid_dates_and_widget_index(self) -> None:
        client = FakeSatoriClient()
        with self.assertRaisesRegex(ValueError, "收入周期开始日期"):
            scrape_native_allocation_data(
                client,  # type: ignore[arg-type]
                self.dashboard_url,
                revenue_start="2026-08-30",
                revenue_end="2026-08-24",
                cumulative_start="2026-04-01",
                cumulative_end="2026-09-02",
            )
        with self.assertRaisesRegex(ValueError, "widget_index=9 超出范围"):
            scrape_native_allocation_data(
                client,  # type: ignore[arg-type]
                self.dashboard_url,
                revenue_start="2026-08-24",
                revenue_end="2026-08-30",
                cumulative_start="2026-04-01",
                cumulative_end="2026-09-02",
                widget_index=9,
            )


if __name__ == "__main__":
    unittest.main()
