"""Only offline simulated XMP pages: never contact production."""
from datetime import date

import pytest

from backend.plugins.tools_xmp_creative import service as xs


def _row(i):
    return {
        "user_material_id": i, "material_id": i, "material_name": f"test-{i}",
        "md5_file_id": f"testhash-{i}", "folder_id": 1,
        "created_time": "2026-11-05 00:00:00",
        "updated_time": "2026-11-05 00:00:00",
    }


@pytest.mark.parametrize("recovers", [True, False])
def test_xmp_duplicate_page_is_retried_but_never_skipped(monkeypatch, recovers):
    monkeypatch.setattr(xs, "PAGE_SIZE", 1)
    monkeypatch.setattr("time.sleep", lambda *_: None)

    class Client:
        def __init__(self):
            self.pages = []
        def read_retry(self, fn, **kwargs):
            kwargs.pop("retry_rate_limit", None)
            return fn(**kwargs)
        def list_materials_page(self, **kwargs):
            p = kwargs["page"]
            self.pages.append(p)
            if p == 1:
                return [_row(1)]
            if p == 2:
                return [_row(2)] if recovers and self.pages.count(2)>1 else [_row(1)]
            return []

    c=Client()
    if recovers:
        result=xs._fetch_materials_by_create_date(c,start=date(2026,11,5),
             end=date(2026,11,5),include_updates=False)
        assert len(result)==2
        assert c.pages == [1,2,2,3]
    else:
        with pytest.raises(Exception,match="分页返回重复"):
            xs._fetch_materials_by_create_date(c,start=date(2026,11,5),
                 end=date(2026,11,5),include_updates=False)
        assert c.pages == [1,2,2,2]
