"""Offline RC4 regression checks; fake identities are not colleague acceptance."""
import asyncio
import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI, Request, HTTPException
from fastapi.testclient import TestClient

from backend.auth import service as auth
from backend.auth.middleware import AuthenticationMiddleware
from backend.plugins.tools_xmp_creative import catalog, catalog_routes, routes, service

BASE = '/api/tools/xmp-creative'
READS = ['/catalog/items?start_date=2026-10-13&end_date=2026-10-21', '/catalog/folders', '/catalog/stats', '/catalog/export.csv?start_date=2026-10-13&end_date=2026-10-21']
MANAGEMENT = [('GET','/meta'),('GET','/settings'),('PATCH','/settings'),('POST','/settings/test'),('GET','/folders?include_api=true'),('POST','/folders/search'),('POST','/crawl'),('GET','/jobs'),('GET','/jobs/abc')]

@pytest.fixture
def client(monkeypatch):
    identities = {'reader': {'id': 2, 'is_admin': False, 'permissions': ['tools.xmp-creative']}, 'denied': {'id': 3, 'is_admin': False, 'permissions': []}, 'admin': {'id': 1, 'is_admin': True, 'permissions': []}, 'fakeadmin': {'id': 4, 'is_admin': False, 'permissions': ['tools.xmp-creative', 'admin.xmp']}}
    monkeypatch.setattr(auth, 'user_from_token', lambda token: identities.get(token))
    app=FastAPI();app.add_middleware(AuthenticationMiddleware);app.include_router(routes.router,prefix=BASE)
    return TestClient(app)

@pytest.mark.parametrize('path',READS)
@pytest.mark.parametrize('role,status',[('guest',401),('denied',403)])
def test_every_read_requires_real_module_access(client, monkeypatch,path,role,status):
    def forbidden(*a,**k):raise AssertionError('unauthorized request reached database')
    for name in ['list_materials','list_folders','stats']:monkeypatch.setattr(catalog,name,forbidden)
    assert client.get(BASE+path,cookies={auth.SESSION_COOKIE:role}).status_code==status

@pytest.mark.parametrize('method,path',MANAGEMENT)
@pytest.mark.parametrize('role,status',[('guest',401),('reader',403),('denied',403),('fakeadmin',403)])
def test_every_manager_api_is_backend_protected(client,monkeypatch,method,path,role,status):
    def forbidden(*a,**k):raise AssertionError('unauthorized manager request reached service')
    for name in ['crawl_videos','search_folders','list_jobs','get_job','get_xc_settings_public','update_xc_settings','test_xmp_connection']:monkeypatch.setattr(service,name,forbidden)
    response=client.request(method,BASE+path,cookies={auth.SESSION_COOKIE:role},json={} if method!='GET' else None)
    assert response.status_code==status

@pytest.mark.parametrize('role',['reader','admin'])
def test_reads_never_use_official_api_or_sync(client,monkeypatch,role):
    def forbidden(*a,**k):raise AssertionError('catalog attempted XMP sync or write')
    monkeypatch.setattr(service,'_make_client',forbidden)
    monkeypatch.setattr(service,'crawl_videos',forbidden)
    monkeypatch.setattr(catalog,'batch_upsert',forbidden)
    monkeypatch.setattr(catalog,'stats',lambda:{'ok':True,'total':1})
    monkeypatch.setattr(catalog,'list_folders',lambda *a:{'ok':True,'items':[]})
    monkeypatch.setattr(catalog,'list_materials',lambda **k:{'ok':True,'items':[{'local_id':'00123456789012345678','name':'=HYPERLINK(1)'}],'total':1,'pages':1})
    for path in READS:
        response=client.get(BASE+path,cookies={auth.SESSION_COOKIE:role})
        assert response.status_code==200
        if 'export.csv' in path:
            assert '00123456789012345678' in response.text
            assert "'=HYPERLINK(1)" in response.text

@pytest.mark.parametrize('method,path',MANAGEMENT)
def test_admin_management_delegates_only_with_admin_identity(client,monkeypatch,method,path):
    calls=[]
    def fake(*a,**k):calls.append(True);return {'ok':True,'jobs':[]}
    for name in ['crawl_videos','search_folders','get_job','get_xc_settings_public','update_xc_settings','test_xmp_connection']:monkeypatch.setattr(service,name,fake)
    monkeypatch.setattr(service,'list_jobs',lambda **k: calls.append(True) or [])
    response=client.request(method,BASE+path,cookies={auth.SESSION_COOKIE:'admin'},json={} if method!='GET' else None)
    assert response.status_code==200
    assert calls

@pytest.mark.parametrize('text',[ '=1','+1','-1','@SUM(1)','  =1','\ttext','\rtext','\ntext',' \t=1'])
def test_csv_formula_and_control_prefixes(text):
    assert catalog_routes._safe_csv_value(text)=="'"+text

def test_csv_preserves_zero_and_local_id():
    assert catalog_routes._safe_csv_value(0)=='0'
    assert catalog_routes._safe_csv_value('0001234567890123456789')=='0001234567890123456789'

@pytest.mark.parametrize('start,end,fid',[('bad','2026-10-21',None),('2026-10-22','2026-10-21',None),('2026-10-13','2026-10-21',0),('2026-10-13','2026-10-21',-1)])
def test_invalid_filters(start,end,fid):
    with pytest.raises(ValueError):catalog._where(start,end,fid)

def test_large_catalog_can_reach_pages_past_one_thousand(monkeypatch):
    calls=[]
    def fake(sql,params=(),*,one=False):
        calls.append((sql,params));return {'total':193794} if one else []
    monkeypatch.setattr(catalog,'_query',fake)
    result=catalog.list_materials(start_date='2026-10-13',end_date='2026-10-21',page=1938,page_size=100,query='a%_')
    assert result['page']==1938 and calls[-1][1][-1]==193700
    assert calls[0][1][-1]=='%a\\%\\_%'

def test_folder_truncation_is_explicit(monkeypatch):
    monkeypatch.setattr(catalog,'_query',lambda *a,**k:[{'folder_id':n} for n in range(301)])
    result=catalog.list_folders()
    assert len(result['items'])==300 and result['truncated'] is True

def test_normalize_preserves_local_id():
    row=catalog.normalize({'id':'9007199254740993','local_id':'0001234567890123456789','folder_id':123,'name':'test','material_type':'video','created_time':'2026-10-21 12:00:00'},folder_type=2,snapshot_at='2026-10-22 00:00:00')
    assert row[2:4]==('9007199254740993','0001234567890123456789')
    assert catalog.normalize({'material_type':'video'},folder_type=1,snapshot_at='2026-10-22') is None

def test_csv_limits_are_explicit(client,monkeypatch):
    monkeypatch.setattr(catalog,'list_materials',lambda **k:{'total':100001})
    assert client.get(BASE+READS[-1],cookies={auth.SESSION_COOKIE:'reader'}).status_code==413

def test_database_error_is_sanitized(client,monkeypatch):
    def fail():raise catalog.CatalogUnavailable('中央素材索引暂不可用')
    monkeypatch.setattr(catalog,'stats',fail)
    response=client.get(BASE+'/catalog/stats',cookies={auth.SESSION_COOKIE:'reader'})
    assert response.status_code==503 and '中央素材索引' in response.text

def test_legacy_agent_calls_fail_closed_without_trusted_request(monkeypatch):
    def forbidden(*a,**k):raise AssertionError('untrusted in-process call reached service')
    monkeypatch.setattr(service,'crawl_videos',forbidden)
    with pytest.raises(HTTPException) as e:asyncio.run(routes.crawl(routes.CrawlRequest()))
    assert e.value.status_code==401
    with pytest.raises(HTTPException) as e:routes.meta()
    assert e.value.status_code==401
