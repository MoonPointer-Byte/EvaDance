"""Regressions for CSV export of >5,000 XMP catalog rows.

No production DB, XMP API, or paid model calls: all records are synthetic.
"""
from __future__ import annotations

import csv
import io
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend.plugins.tools_xmp_creative import catalog_routes, catalog_read


def _client(monkeypatch, total: int):
    batches = []
    calls = []
    def fake_list_items(**kwargs):
        calls.append(("count", kwargs))
        return {"total": total, "ok": True, "page": 1, "page_size": 1,
                "items": [], "pages": total}
    def fake_iter_export_batches(**kwargs):
        calls.append(("stream", kwargs))
        for start in range(0, total, 500):
            yield [
                {"local_id": str(i + 1), "name": f"asset-{i + 1}.mp4",
                 "folder_name": "clip", "folder_id": 123,
                 "designer": "付薇", "tags": "safe", "created_time": "2026-11-03",
                 "video_url": f"https://example.invalid/{i + 1}.mp4"}
                for i in range(start, min(start + 500, total))
            ]
    monkeypatch.setattr(catalog_routes, "_allowed", lambda _request: None)
    monkeypatch.setattr(catalog_read, "list_items", fake_list_items)
    monkeypatch.setattr(catalog_read, "iter_export_batches", fake_iter_export_batches)
    app = FastAPI()
    app.include_router(catalog_routes.router, prefix="/api/tools/xmp-creative")
    return TestClient(app), calls


@pytest.mark.parametrize("total", [0, 4999, 5000, 5001, 8167, 50_000])
def test_large_csv_complete_no_5000_limit(monkeypatch, total):
    client, calls = _client(monkeypatch, total)
    r = client.get("/api/tools/xmp-creative/catalog/export.csv",
                   params={"start_date": "2026-10-23", "end_date": "2026-11-04",
                           "designer": "付薇"})
    assert r.status_code == 200, r.text[:240]
    assert r.headers["x-eva-export-count"] == str(total)
    assert r.text.startswith("\ufeff")
    data = list(csv.reader(io.StringIO(r.text.lstrip("\ufeff"))))
    assert len(data) == total + 1
    assert data[0][0] == "Local ID"
    if total:
        assert data[1][0] == "1"
        assert data[-1][0] == str(total)
    assert calls[0][0] == "count"
    assert calls[0][1]["designer"] == "付薇"
    assert len(calls) == 2
    if total:
        assert calls[1][1]["designer"] == "付薇"
        assert calls[1][1]["start_date"] == "2026-10-23"


def test_large_csv_export_limit_is_explicit_not_silent(monkeypatch):
    client, calls = _client(monkeypatch, 100_001)
    r = client.get("/api/tools/xmp-creative/catalog/export.csv",
                   params={"start_date": "2026-11-03", "end_date": "2026-11-04"})
    assert r.status_code == 422
    assert "100000" in r.json()["detail"]
    assert [k for k, _ in calls] == ["count"]


def test_csv_excel_formula_injection_escaped(monkeypatch):
    client, calls = _client(monkeypatch, 1)
    def rows(**kwargs):
        yield [{"local_id": "1", "name": '=HYPERLINK("http://bad.invalid")',
                "folder_name": "clip", "folder_id": 123, "designer": "付薇",
                "tags": "", "created_time": "2026-11-03", "video_url": "https://example.invalid/1.mp4"}]
    monkeypatch.setattr(catalog_read, "iter_export_batches", rows)
    r = client.get("/api/tools/xmp-creative/catalog/export.csv",
                   params={"start_date": "2026-11-03", "end_date": "2026-11-04"})
    assert r.status_code == 200
    data = list(csv.reader(io.StringIO(r.text.lstrip("\ufeff"))))
    assert data[1][1].startswith("'=")
