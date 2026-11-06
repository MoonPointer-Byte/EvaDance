"""XMP page-size regression without network calls or production database."""
from datetime import date

from backend.plugins.tools_xmp_creative import service


def test_opt_in_v2_page_size_and_daily_window(monkeypatch):
    assert service.PAGE_SIZE == 50  # conservative production default
    monkeypatch.setattr(service, 'PAGE_SIZE', 200)  # controlled pilot only
    requests = []

    class FakeClient:
        def read_retry(self, fn, *, retry_rate_limit=False, **kwargs):
            return fn(**kwargs)

        def list_materials_page(self, **kwargs):
            requests.append(kwargs)
            return []

    result = service._fetch_materials_by_create_date(
        FakeClient(),
        start=date(2026, 11, 4),
        end=date(2026, 11, 4),
        include_updates=False,
    )
    assert result == []
    assert len(requests) == 1
    assert requests[0]["page_size"] == 200
    assert requests[0]["page"] == 1
    assert requests[0]["start_date"] == "2026-11-04"
    assert requests[0]["end_date"] == "2026-11-04"
