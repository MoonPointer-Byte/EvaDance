"""XMP 后台同步去重与取消检查。"""

from __future__ import annotations

from datetime import date

import pytest


def test_crawl_reuses_running_job_instead_of_queuing(monkeypatch):
    from backend.plugins.tools_xmp_creative import service

    active = {
        "job_id": "active-job-id",
        "status": "running",
        "item_count": 992,
        "error_summary": "拉取中",
    }
    monkeypatch.setattr(service, "_ensure_tables", lambda: None)
    monkeypatch.setattr(service, "ensure_xc_settings", lambda: {"folder_type": 2})
    monkeypatch.setattr(service, "_running_job", lambda: active)

    def unexpected(*_args, **_kwargs):
        raise AssertionError("已有运行任务时不应写入数据库或提交新 Future")

    monkeypatch.setattr(service, "execute", unexpected)
    monkeypatch.setattr(service, "_crawl_executor", unexpected)

    result = service.crawl_videos(
        start_date="2026-06-23",
        end_date="2026-06-26",
        background=True,
    )

    assert result["job_id"] == "active-job-id"
    assert result["status"] == "running"
    assert result["count"] == 992
    assert result["reused_existing"] is True
    assert "未重复加入队列" in result["message"]


def test_fetch_stops_before_api_call_when_job_was_cancelled(monkeypatch):
    from backend.plugins.tools_xmp_creative import service

    class FakeClient:
        def list_materials_page(self, **_kwargs):
            raise AssertionError("任务已取消时不应继续调用 XMP API")

    monkeypatch.setattr(service, "_job_is_running", lambda _job_id: False)

    with pytest.raises(service.XmpApiError, match="已取消"):
        service._fetch_materials_by_create_date(
            FakeClient(),
            start=date(2026, 6, 23),
            end=date(2026, 6, 26),
            job_id="cancelled-job-id",
        )


import importlib.util
import json
from pathlib import Path
from backend.plugins.tools_xmp_creative import service, catalog

def test_failed_api_page_is_retried_then_fails_not_silent_success(monkeypatch):
    calls=[]
    class Fake:
        def list_materials_page(self,**k):calls.append(k);raise service.XmpApiError('rate limit')
    monkeypatch.setattr(service,'_job_is_running',lambda _:True)
    monkeypatch.setattr(service,'_job_progress',lambda *a,**k:None)
    import time
    monkeypatch.setattr(time,'sleep',lambda _:None)
    with pytest.raises(service.XmpApiError):service._fetch_materials_by_create_date(Fake(),start=date(2026,10,21),end=date(2026,10,21),job_id='test')
    assert len(calls)==3 and all(c['page']==1 for c in calls)


def test_successful_sync_indexes_locally_in_batches(monkeypatch,tmp_path):
    rows=[{'id':str(n),'local_id':'000'+str(n),'folder_id':1,'created_time':'2026-10-21 12:00:00','material_type':'video'} for n in range(501)]
    monkeypatch.setattr(service,'_make_client',lambda **k:object())
    monkeypatch.setattr(service,'_fetch_materials_by_create_date',lambda *a,**k:rows)
    monkeypatch.setattr(service,'_job_is_running',lambda _:True)
    monkeypatch.setattr(service,'_job_progress',lambda *a,**k:None)
    monkeypatch.setattr(service,'module_data_dir',lambda *a:tmp_path)
    monkeypatch.setattr(service,'execute',lambda *a,**k:None)
    batches=[]
    monkeypatch.setattr(catalog,'batch_upsert',lambda rows: batches.append(list(rows)) or len(rows))
    service._crawl_job_body(job_id='offline-test',start=date(2026,10,21),end=date(2026,10,21),folder_type=2)
    assert list(map(len,batches))==[250,250,1]
    assert len(list(tmp_path.glob('materials_*.json')))==1
    assert sum(map(len,batches))==501


def test_importer_dry_run_skips_partial_and_recovered_without_database(tmp_path,monkeypatch,capsys):
    root=tmp_path/'xmp-creative';sub=root/'2026-10-21';sub.mkdir(parents=True)
    doc={'folder_type':2,'fetched_at':'2026-10-21 12:00:00','count':0,'items':[]}
    (sub/'materials_valid.json').write_text(json.dumps(doc))
    (sub/'materials_partial.json').write_text(json.dumps(dict(doc,complete=False)))
    (sub/'materials_badcount.json').write_text(json.dumps(dict(doc,count=5)))
    (sub/'materials_personal.json').write_text(json.dumps(dict(doc,folder_type=1)))
    (sub/'materials_test_recovered.json').write_text(json.dumps(doc))
    spec=importlib.util.spec_from_file_location('xmp_import',Path(__file__).resolve().parents[1]/'scripts/xmp-catalog-import.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    monkeypatch.setattr('sys.argv',['import','--source-root',str(root)])
    assert module.main()==0
    out=capsys.readouterr().out
    assert 'DRY_RUN_VALID_SNAPSHOT' in out and "'processed_files': 1" in out and "'skipped_files': 4" in out
