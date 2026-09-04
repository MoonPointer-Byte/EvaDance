"""build_query_parameters 日期参数名映射。"""

from backend.integrations.satori_scraper.scraper import build_query_parameters


def test_maps_date_to_query_daterange_not_DateRange():
    defs = [
        {"name": "appcode", "type": "enum", "value": ["A1177"]},
        {"name": "copyright", "type": "query", "value": ["ALL"]},
        {"name": "daterange", "type": "date-range", "value": "d_this_month"},
        {"name": "cycle", "type": "enum", "value": "天"},
    ]
    out = build_query_parameters(
        [],
        {
            "DateRange": {"start": "2026-08-28", "end": "2026-09-03"},
            "cycle": "天",
            "appcode": ["A1177", "A1181"],
            "分组依据": ["总览"],  # 未知参数应剔除
        },
        query_param_defs=defs,
    )
    assert "daterange" in out
    assert out["daterange"] == {"start": "2026-08-28", "end": "2026-09-03"}
    assert "DateRange" not in out
    assert "分组依据" not in out
    assert out["cycle"] == "天"
    assert out["appcode"] == ["A1177", "A1181"]


def test_keeps_DateRange_when_query_uses_it():
    defs = [
        {"name": "DateRange", "type": "date-range", "value": "d_last_7_days"},
        {"name": "cycle", "type": "enum", "value": "天"},
        {"name": "分组依据", "type": "enum", "value": ["总览"]},
    ]
    out = build_query_parameters(
        [],
        {"daterange": {"start": "2026-08-21", "end": "2026-09-03"}, "cycle": "天"},
        query_param_defs=defs,
    )
    assert out["DateRange"] == {"start": "2026-08-21", "end": "2026-09-03"}
    assert "daterange" not in out
    assert out["分组依据"] == ["总览"]
