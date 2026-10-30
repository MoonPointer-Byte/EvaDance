"""Shared review must never certify a replaced XMP video. Mocked database only."""
from datetime import datetime, timedelta
from backend.plugins.tools_video_review import review_registry as registry


def row(digest, status='completed'):
    return {'metadata_scope':'a'*64,'local_id':'34187680','review_version':'vr2:'+'a'*64,'md5_file_id':digest,'state':status,'lease_expires_at':datetime.now()+timedelta(hours=1)}


def run(monkeypatch, data):
    class Cur:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, query, params=None):
            if 'FROM vr_xmp_review_registry' in query: assert 'md5_file_id' in query
        def fetchall(self): return [data]
    class Db:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def cursor(self): return Cur()
    monkeypatch.setattr(registry, 'enabled', lambda: True)
    monkeypatch.setattr(registry, 'db_conn', lambda: Db())
    m={'platform':'xmp','metadata_source':'xmp_api','metadata_scope':'a'*64,'local_id':'34187680','md5_file_id':'md5-new'}
    return registry.query([m], 'vr2:'+'a'*64)


def test_old_digest_cannot_certify_new_content(monkeypatch):
    assert run(monkeypatch,row('md5-old'))['completed'] == []


def test_exact_digest_can_certify_completed(monkeypatch):
    assert len(run(monkeypatch,row('md5-new'))['completed']) == 1


def test_old_pending_lease_still_prevents_concurrent_paid_job(monkeypatch):
    res=run(monkeypatch,row('md5-old', 'pending'))
    assert res['completed'] == [] and len(res['pending']) == 1


def test_unenabled_feature_is_db_independent(monkeypatch):
    monkeypatch.setattr(registry,'enabled',lambda:False)
    monkeypatch.setattr(registry,'db_conn',lambda: (_ for _ in ()).throw(AssertionError('DB should not be accessed')))
    assert registry.query([], 'vr2:'+'a'*64)['registry_enabled'] is False
