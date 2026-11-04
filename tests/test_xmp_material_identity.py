"""Offline identity tests: network, production SQL and media processes are forbidden."""
from copy import deepcopy
from datetime import date
import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace
import pytest
from fastapi import HTTPException,FastAPI
from fastapi.testclient import TestClient
from backend.plugins.tools_xmp_creative import materials as m,service as xs,routes as xr
from backend.plugins.tools_video_review import service as vs,routes as vr
from backend.integrations.xmp_scraper.client import XmpApiError,XmpClient
from backend.integrations.video_review import material_identity as identity,check_dramas as runner

USER={'id':2,'permissions':['tools.xmp-creative','tools.video-review']}
ADMIN={'id':1,'permissions':USER['permissions']+['eva.account.manage']}
def row(i,name=None,url=None,folder=10):
    return dict(user_material_id=int(i),material_id=900,material_name=name or f'第{i}集.mp4',md5_file_id=f'md5-{i}',file_url=url or f'https://mock.invalid/video/{i}.mp4',folder_id=folder,material_type='video',is_deleted=0,updated_time='2026-10-14 07:00:00')
class FakeClient:
    base_url='https://mock.invalid';client_id='TEST-client';client_secret='TEST-secret'
    def __init__(self,rows,auth=4,error=None):self.rows=rows;self.calls=[];self.auth=auth;self.error=error
    def list_materials_page(self,**kw):
        self.calls.append(kw)
        if self.error:raise self.error
        if kw.get('page',1)>1:return []
        ids=kw.get('user_material_id')
        return deepcopy([r for r in self.rows if ids is None or str(r['user_material_id']) in ids])
    def list_folders(self,**kw):
        return [dict(folder_id=i,folder_type=2,auth_type=self.auth) for i in kw.get('parent_folder_id',[])]
    def read_retry(self,call,**kw):kw.pop('retry_rate_limit',None);return call(**kw)

@pytest.fixture(autouse=True)
def isolated(monkeypatch,tmp_path):
    def forbidden(*args,**kwargs):raise AssertionError('forbidden production/network/media operation')
    import requests,pymysql,subprocess
    monkeypatch.setattr(requests.Session,'request',forbidden)
    monkeypatch.setattr(pymysql,'connect',forbidden)
    monkeypatch.setattr(subprocess,'Popen',forbidden)
    for mod in (xs,vs):
        for name in ('execute','fetchone','fetchall'):
            if hasattr(mod,name):monkeypatch.setattr(mod,name,forbidden)
    monkeypatch.setattr(xs,'module_data_dir',lambda *parts: _dir(tmp_path/'xmp'/Path(*parts[2:])))
    monkeypatch.setattr(vs,'module_data_dir',lambda *parts: _dir(tmp_path/'review'/Path(*parts[2:])))
    monkeypatch.delenv('EVA_UPDATER_ROOT',raising=False)
    monkeypatch.delenv('XMP_METADATA_BROKER_URL',raising=False)
    monkeypatch.setenv('XMP_SERVICE_MODE','client')
    monkeypatch.setenv('XMP_BROKER_DATA_DIR',str(_dir(tmp_path/'xmp')))
    monkeypatch.delenv('XMP_SYNC_SCHEDULE_ENABLED',raising=False)
    monkeypatch.delenv('DRAMA_MATERIALS_FILE',raising=False)
    monkeypatch.setenv('DRAMA_API_KEY','TEST-not-a-real-key')
    monkeypatch.setattr(xs,'_job_progress',lambda *a,**kw:None)
    monkeypatch.setattr(xs,'_write_checkpoint',lambda *a,**kw:None)
    return tmp_path

def _dir(path):path.mkdir(parents=True,exist_ok=True);return path

def test_batch_five_without_url_and_same_names(tmp_path):
    rows=[row(i,'同名.mp4' if i<3 else None) for i in range(1,6)]
    c=FakeClient(rows);index=m.Index(tmp_path)
    result=m.resolve(['1','2','3','4','5'],USER,client=c,index=index)
    assert result['ready']==5 and len(c.calls)==1
    assert len({r['asset_key'] for r in result['items']})==5
    assert all(r['workspace_id'] is None for r in result['items'])
    assert 'TEST-secret' not in json.dumps(result)
    assert result['items'][0]['original_filename']==result['items'][1]['original_filename']
    c.error=XmpApiError('network');assert m.resolve(['1'],USER,client=c,index=index)['ready']==1

@pytest.mark.parametrize('user,status',[(None,401),({'id':None,'permissions':USER['permissions']},401),({'id':2,'permissions':['tools.video-review']},403)])
def test_identity_permissions_before_client_creation(user,status):
    with pytest.raises(HTTPException) as e:m.resolve(['1'],user)
    assert e.value.status_code==status

@pytest.mark.parametrize('auth', [1,2])
def test_company_admin_credentials_do_not_reveal_private_folders(tmp_path,auth):
    c=FakeClient([row(1)],auth=auth);index=m.Index(tmp_path)
    r=m.resolve(['1'],USER,client=c,index=index)['items'][0]
    assert r['video_url'] is None and r['original_filename'] is None
    assert m.resolve(['1'],ADMIN,client=c,index=index)['ready']==1

@pytest.mark.parametrize('code,reason',[(403,'permission_denied'),(429,'rate_limited'),(503,'api_unavailable')])
def test_api_errors_keep_stale_index_but_never_return_stale_url(tmp_path,code,reason):
    c=FakeClient([row(1)],error=XmpApiError('TEST upstream',code=code));index=m.Index(tmp_path)
    scope=m.client_scope(c);index.put(scope,[row(1)],stamp=1)
    result=m.resolve(['1'],USER,client=c,index=index)
    assert result['items'][0]['error']==reason and result['ready']==0
    assert index.get(scope,['1'])['1'][0]['material_name']=='第1集.mp4'

def test_partial_and_fragment_lookup(tmp_path):
    c=FakeClient([row(1)]);index=m.Index(tmp_path)
    r=m.resolve(['1','2'],USER,client=c,index=index)
    assert r['ready']==1 and r['items'][1]['local_id']=='2'
    look=m.lookup_urls([row(1)['file_url']+'#t=2'],USER,client=c,index=index)['items'][0]
    assert look['local_id']=='1' and look['original_filename']=='第1集.mp4'
    assert identity.canonical_url('https://mock.invalid/a.mp4?token=a#t=2')=='https://mock.invalid/a.mp4?token=a'
    assert identity.canonical_url('https://mock.invalid/a.mp4?token=b')!='https://mock.invalid/a.mp4?token=a'

def test_url_rotation_keeps_identity_but_rename_and_content_require_new_preview(tmp_path):
    c=FakeClient([row(1)]);index=m.Index(tmp_path)
    old=m.resolve(['1'],USER,client=c,index=index)['items']
    resolver=lambda ids,user,force:m.resolve(ids,user,force=force,client=c,index=index)
    c.rows[0]['file_url']='https://mock.invalid/new.mp4'
    assert m.validate_submission(old,USER,resolver)[0]['asset_key']==old[0]['asset_key']
    c.rows[0]['material_name']='重命名.mp4'
    with pytest.raises(HTTPException,match='已更新'):m.validate_submission(old,USER,resolver)
    c.rows[0]['material_name']=old[0]['original_filename'];c.rows[0]['md5_file_id']='replacement'
    with pytest.raises(HTTPException,match='已更新'):m.validate_submission(old,USER,resolver)

def test_no_name_or_no_md5_cannot_be_ready(tmp_path):
    raw=row(1);raw.pop('material_name');c=FakeClient([raw]);index=m.Index(tmp_path)
    assert m.resolve(['1'],USER,client=c,index=index)['items'][0]['url_status']=='incomplete'
    with pytest.raises(HTTPException):m.validate_submission([{'platform':'xmp','local_id':'1'}],USER,lambda *a,**k:{'items':[]})

def test_ambiguous_cdn_url_never_guesses_name(tmp_path):
    rows=[row(1,url='https://mock.invalid/shared.mp4'),row(2,url='https://mock.invalid/shared.mp4')]
    c=FakeClient(rows);index=m.Index(tmp_path);m.resolve(['1','2'],USER,client=c,index=index)
    r=m.lookup_urls([rows[0]['file_url']],USER,client=c,index=index)['items'][0]
    assert r['url_status']=='ambiguous' and r['local_id'] is None and r['original_filename'] is None

def test_cache_import_requires_company_scope_and_complete_success(tmp_path):
    c=FakeClient([row(1)]);index=m.Index(tmp_path);scope=m.client_scope(c);out=_dir(tmp_path/'2026-10-14')
    for i,doc in enumerate([{'items':[row(1)]},{'credential_scope':scope,'items':[row(2)],'complete':False},{'credential_scope':scope,'items':[row(3)],'complete':True}]):
        (out/f'materials_{i}.json').write_text(json.dumps(doc))
    import hashlib,socket
    monkey_node='TEST-import-node'
    from unittest.mock import patch
    f=out/'materials_2.json';csv=f.with_suffix('.csv');csv.write_text('TEST csv')
    f.with_suffix(f.suffix+'.receipt.json').write_text(json.dumps({'source_node_id':monkey_node,'source_host':socket.gethostname().lower().rstrip('.'),'credential_scope':scope,'json_sha256':hashlib.sha256(f.read_bytes()).hexdigest(),'csv_sha256':hashlib.sha256(csv.read_bytes()).hexdigest()}))
    with patch.dict(os.environ,{'XMP_SERVICE_NODE_ID':monkey_node}):index.import_sync(scope)
    assert set(index.get(scope,['1','2','3']))=={'3'}
    assert not index.get('other-company',['3'])
    assert index.path.stat().st_mode & 0o777==0o600

def test_update_query_preserves_distinct_local_ids_shared_material_id(monkeypatch):
    c=FakeClient([row(1),row(2)])
    records=xs._fetch_materials_by_create_date(c,start=date(2026,10,14),end=date(2026,10,14))
    assert len(records)==2
    assert any(x.get('start_date_up') for x in c.calls)
    assert all(not(x.get('start_date') and x.get('start_date_up')) for x in c.calls)

def test_repeated_pagination_is_failure_not_partial_success(monkeypatch):
    c=FakeClient([row(1)]);monkeypatch.setattr(xs,'PAGE_SIZE',1)
    c.list_materials_page=lambda **kw:[row(1)]
    with pytest.raises(XmpApiError,match='重复'):xs._fetch_materials_by_create_date(c,start=date(2026,10,14),end=date(2026,10,14))

def test_failure_does_not_advance_sync_watermark_or_index(monkeypatch,tmp_path):
    c=FakeClient([row(1)]);root=xs.module_data_dir('tools',xs.MODULE_CODE);index=m.Index(root);scope=m.client_scope(c)
    index.put(scope,[row(2)])
    cursor=root/f'last-complete-{scope}.json';cursor.write_text(json.dumps({'updated_through':'2026-10-13'}))
    monkeypatch.setattr(xs,'_make_client',lambda **kw:c)
    from backend.plugins.tools_xmp_creative import sync_lease
    fake=SimpleNamespace(assert_valid=lambda:None,watermark=lambda scope:date(2026,10,13),publish=lambda callback:callback(),complete=lambda *a,**k:(_ for _ in ()).throw(RuntimeError('TEST SQL failure')))
    marker=sync_lease.CURRENT.set(fake)
    monkeypatch.setattr(xs,'execute',lambda *a: (_ for _ in ()).throw(RuntimeError('TEST SQL failure')))
    with pytest.raises(RuntimeError):xs._crawl_job_body(job_id='test',start=date.today(),end=date.today(),folder_type=2)
    assert json.loads(cursor.read_text())['updated_through']=='2026-10-13'
    index.import_sync(scope);assert set(index.get(scope,['1','2']))=={'2'}
    sync_lease.CURRENT.reset(marker)

def test_colleague_never_registers_schedule_or_direct_company_api(monkeypatch):
    monkeypatch.setenv('EVA_UPDATER_ROOT','/TEST/client')
    xs.register_schedule_jobs();xs.run_scheduled_crawl()
    with pytest.raises(HTTPException,match='指定的素材服务'):m.resolve(['1'],USER)

def test_retries_permission_and_rate_limits(monkeypatch):
    import backend.integrations.xmp_scraper.client as client
    sleeps=[];monkeypatch.setattr(client.time,'sleep',sleeps.append)
    c=XmpClient(client_id='TEST',client_secret='TEST')
    calls=[]
    def flaky():
        calls.append(1)
        if len(calls)<3:raise XmpApiError('temporarily down',code=503)
        return ['OK']
    assert c.read_retry(flaky)==['OK'] and sleeps==[1,2]
    def denied():raise XmpApiError('denied',code=403)
    with pytest.raises(XmpApiError):c.read_retry(denied)
    def limited():raise XmpApiError('too frequent',code=429)
    with pytest.raises(XmpApiError):c.read_retry(limited)
    assert sleeps==[1,2]

def test_rolling_quota_is_shared_across_clients(monkeypatch,tmp_path):
    import backend.integrations.xmp_scraper.rate_limit as quota
    import backend.paths
    monkeypatch.setattr(backend.paths,'PROJECT_ROOT',tmp_path)
    clock=[1000.0];monkeypatch.setattr(quota.time,'time',lambda:clock[0])
    monkeypatch.setattr(quota.time,'sleep',lambda seconds:clock.__setitem__(0,clock[0]+seconds))
    for _ in range(41):quota.reserve('https://mock.invalid','TEST',0)
    stamps=json.loads(next((tmp_path/'xmp/api-quota').glob('*.json')).read_text())
    assert clock[0]>=1064-1e-6 and len(stamps)<=40

def request(user=USER):return SimpleNamespace(state=SimpleNamespace(user=user),cookies={},headers={})

def test_approved_users_can_query_xmp_folders_and_jobs_but_unapproved_cannot(monkeypatch):
    # Business module access is granted after approval, not reserved for EVA administrators.
    monkeypatch.setattr(xr.svc, 'search_folders', lambda **kwargs: {'items': []})
    monkeypatch.setattr(xr.svc, 'get_job', lambda job_id: {'job_id': job_id, 'status': 'done'})
    assert xr.folders(request(USER)) == {'items': []}
    assert xr.job_detail('permitted-job', request(USER))['status'] == 'done'
    denied = {'id': 3, 'permissions': ['tools.video-review']}
    with pytest.raises(HTTPException) as e: xr.folders(request(denied))
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e: xr.job_detail('private-job',request(denied))
    assert e.value.status_code == 403


def test_start_revalidates_snapshot_and_rotates_url_before_job(monkeypatch,tmp_path):
    c=FakeClient([row(1)]);index=m.Index(tmp_path);old=m.resolve(['1'],USER,client=c,index=index)['items'];c.rows[0]['file_url']='https://mock.invalid/rotated.mp4'
    monkeypatch.setattr(m,'request_query',lambda req,ids,force:m.resolve(ids,req.state.user,force=force,client=c,index=index))
    got=[];monkeypatch.setattr(vs,'start_job',lambda payload:got.append(payload) or {'ok':True})
    vr.start(vr.StartRequest(urls=[old[0]['video_url']+'#t=2'],inputs=[old[0]['video_url']],materials=old),request())
    assert got[0]['urls']==[c.rows[0]['file_url']] and got[0]['inputs']==[] and got[0]['owner_user_id']==2
    c.auth=2
    with pytest.raises(HTTPException):vr.start(vr.StartRequest(urls=[old[0]['video_url']],materials=old),request())
    assert len(got)==1

def test_excel_out_of_order_shared_url_names_and_ordinary_video(monkeypatch,tmp_path):
    c=FakeClient([row(1,'同名.mp4'),row(2,'同名.mp4'),row(3,'=公式.mp4',url=row(1)['file_url'])]);index=m.Index(tmp_path)
    mats=m.resolve(['1','2','3'],USER,client=c,index=index)['items']
    for r in mats:r['input_path']=r['video_url']
    f=tmp_path/'identities.json';f.write_text(json.dumps(mats));monkeypatch.setenv('DRAMA_MATERIALS_FILE',str(f))
    def result(path):return {'path':path,'file':'cdn-hash.mp4','status':'正常','pip_found':False,'pip_corner':'','continued_found':True,'continued_text':'','error':''}
    out=tmp_path/'report.xlsx'
    runner.write_excel([result(mats[1]['video_url']),result(mats[0]['video_url']+'#t=1'),result('https://mock.invalid/ordinary.mp4')],out)
    import openpyxl
    ws=openpyxl.load_workbook(out).worksheets[0];records=list(ws.values);headers=list(records[0]);data=records[1:]
    assert [r[headers.index('Local ID')] for r in data]==['2','1','3',None]
    assert [r[headers.index('原始文件名')] for r in data][:3]==['同名.mp4','同名.mp4','=公式.mp4']
    assert ws.cell(4,34).data_type=='s'
    assert [r[headers.index('素材键')] for r in data][:3]==[mats[1]['asset_key'],mats[0]['asset_key'],mats[2]['asset_key']]
    assert data[3][1]=='cdn-hash.mp4'

def test_job_storage_and_force_download_mapping_do_not_depend_on_name_order(monkeypatch,tmp_path):
    monkeypatch.setattr(vs,'ensure_vr_settings',lambda:{'api_key':'TEST','ffmpeg_dir':'/TEST'})
    monkeypatch.setattr(vs,'resolve_ffmpeg_dir',lambda *_:'/TEST')
    monkeypatch.setattr(vs,'_ensure_tables',lambda:None)
    monkeypatch.setattr(vs,'_running_ids_unlocked',lambda:[])
    monkeypatch.setattr(vs,'max_concurrent_jobs',lambda:4)
    monkeypatch.setattr(vs,'threading',SimpleNamespace(Thread=lambda **kw:SimpleNamespace(start=lambda:None),Event=threading.Event))
    sql=[];monkeypatch.setattr(vs,'execute',lambda q,args:sql.append((q,args)))
    def materialize(raw,*,inbox,input_bindings,**kw):
        # Real download is deliberately forbidden; emulate resolved paths in reverse order.
        paths=[]
        for i,u in enumerate(reversed(raw)):
            path=str(tmp_path/f'mock-{i}.mp4');Path(path).write_bytes(b'TEST-no-video')
            input_bindings[identity.canonical_url(u)]=path;paths.append(path)
        return paths,[]
    monkeypatch.setattr(vs,'materialize_inputs',materialize)
    mats=m.resolve(['1','2'],ADMIN,client=FakeClient([row(1,'same.mp4'),row(2,'same.mp4')]),index=m.Index(tmp_path))['items']
    r=vs.start_job({'urls':[x['video_url'] for x in mats],'materials':mats,'owner_user_id':2})
    assert r['materials'][0]['input_path'].endswith('mock-1.mp4') and r['materials'][1]['input_path'].endswith('mock-0.mp4')
    options=json.loads(sql[0][1][5]);assert options['materials']==r['materials']
    assert Path(r['artifact_dir'],'material_identities.json').is_file()
    with vs._job_lock:vs._jobs.pop(r['job_id'],None)

def test_real_materialize_force_download_binds_identical_names_to_exact_sources(monkeypatch,tmp_path):
    monkeypatch.setenv('VIDEO_REVIEW_FORCE_DOWNLOAD','1')
    monkeypatch.setattr(vs,'_download_url_to',lambda url,dest,**kw:dest.write_bytes(b'TEST-no-real-video'))
    urls=['https://mock.invalid/one.mp4','https://mock.invalid/two.mp4'];bindings={}
    paths,bad=vs.materialize_inputs(urls,inbox=tmp_path,url_names={u:'同名.mp4' for u in urls},input_bindings=bindings)
    assert not bad and len(paths)==2 and paths[0]!=paths[1]
    assert bindings[urls[0]]==paths[0] and bindings[urls[1]]==paths[1]

def test_startup_does_not_rewrite_shared_running_jobs(monkeypatch):
    monkeypatch.setattr(xs,'fetchall',lambda *a:[{'job_id':'still-active-on-another-host'}])
    xs.recover_stale_jobs_on_startup()  # execute() remains forbidden by fixture.

def test_http_auth_guest_cannot_query_or_submit_xmp_even_when_review_is_open(monkeypatch,tmp_path):
    from backend.auth import service as auth
    from backend.auth.middleware import AuthenticationMiddleware
    app=FastAPI();app.include_router(xr.router,prefix='/api/tools/xmp-creative');app.include_router(vr.router,prefix='/api/tools/video-review')
    app.add_middleware(AuthenticationMiddleware)
    monkeypatch.setattr(auth,'user_from_token',lambda token:USER if token=='TEST-user' else None)
    monkeypatch.setenv('VIDEO_REVIEW_OPEN_ACCESS','1')
    c=FakeClient([row(1)]);index=m.Index(tmp_path)
    monkeypatch.setattr(xs,'_make_client',lambda **kw:c)
    from backend.plugins.tools_xmp_creative import broker_policy
    monkeypatch.setattr(broker_policy,'require_owner',lambda:None)
    from backend.services import module_settings
    monkeypatch.setattr(module_settings,'module_data_dir',lambda *parts:tmp_path)
    client=TestClient(app)  # No native app or lifespan/DB initialization is run.
    assert client.post('/api/tools/xmp-creative/materials/resolve',json={'local_ids':['1']}).status_code==401
    assert client.post('/api/tools/video-review/start',json={'materials':[{'platform':'xmp','local_id':'1'}]}).status_code==401
    from backend.auth.service import SESSION_COOKIE
    client.cookies.set(SESSION_COOKIE,'TEST-user')
    response=client.post('/api/tools/xmp-creative/materials/resolve',json={'local_ids':['1']})
    assert response.status_code==200 and response.json()['ready']==1
    assert client.post('/api/tools/xmp-creative/materials/resolve',json={'local_ids':['guess']}).status_code==422

def test_colleague_broker_forwards_eva_session_only_and_refuses_redirects(monkeypatch):
    from backend.auth.service import SESSION_COOKIE
    import backend.integrations.direct_session as ds
    monkeypatch.setenv('EVA_UPDATER_ROOT','/TEST/client');monkeypatch.setenv('XMP_METADATA_BROKER_URL','https://broker.example.test')
    got=[]
    def post(url,**kw):got.append((url,kw));return SimpleNamespace(status_code=200,json=lambda:{'ok':True,'items':[]})
    monkeypatch.setattr(ds,'direct_session',lambda:SimpleNamespace(post=post))
    req=request();req.cookies={SESSION_COOKIE:'TEST-session'}
    assert m.request_query(req,['1'])['items']==[]
    assert got[0][1]['cookies']=={SESSION_COOKIE:'TEST-session'}
    assert got[0][1]['allow_redirects'] is False
    assert 'client_secret' not in json.dumps(got) and 'Client Secret' not in json.dumps(got)
    req.headers={'x-eva-xmp-broker-hop':'1'}
    with pytest.raises(HTTPException,match='循环'):m.request_query(req,['1'])

def test_legacy_admin_users_permission_alone_cannot_access_private_folder(tmp_path):
    user={**USER,'roles':['user'],'permissions':USER['permissions']+['admin.users']}
    assert not m.manager(user)
    r=m.resolve(['1'],user,client=FakeClient([row(1)],auth=2),index=m.Index(tmp_path))
    assert r['ready']==0

def test_broker_delegate_never_registers_or_executes_full_company_sync(monkeypatch):
    monkeypatch.setenv('XMP_METADATA_BROKER_URL','https://broker.example.test')
    xs.register_schedule_jobs();xs.run_scheduled_crawl()
    with pytest.raises(HTTPException,match='指定的素材服务'):xs.crawl_videos()


def test_provider_http_429_is_preserved_even_with_business_error_code(monkeypatch):
    c=XmpClient(client_id='TEST',client_secret='TEST');monkeypatch.setattr(c,'_throttle',lambda:None)
    monkeypatch.setattr(c._session,'post',lambda *a,**kw:SimpleNamespace(status_code=429,text='TEST',json=lambda:{'code':123,'msg':'slow down'}))
    with pytest.raises(XmpApiError) as e:c.post('/v2/media/material/list',{'user_material_id':['1']})
    assert e.value.code==429

def test_full_mock_job_engine_persistence_preview_and_excel_download(monkeypatch,tmp_path):
    monkeypatch.setattr(vs,'ensure_vr_settings',lambda:{'api_key':'TEST','ffmpeg_dir':'/TEST'})
    monkeypatch.setattr(vs,'resolve_ffmpeg_dir',lambda *_:'/TEST')
    monkeypatch.setattr(vs,'_ensure_tables',lambda:None)
    monkeypatch.setattr(vs,'_running_ids_unlocked',lambda:[])
    monkeypatch.setattr(vs,'max_concurrent_jobs',lambda:4)
    monkeypatch.setattr(vs,'_probe_remote_url',lambda *a,**kw:None)
    monkeypatch.setattr(vs,'reports_root',lambda:_dir(tmp_path/'reports'))
    jobs=[];monkeypatch.setattr(vs,'threading',SimpleNamespace(Thread=lambda **kw:jobs.append(kw['args']) or SimpleNamespace(start=lambda:None),Event=threading.Event))
    sql=[];monkeypatch.setattr(vs,'execute',lambda q,args:sql.append((q,args)))
    rows=[row(i,'同名.mp4' if i<3 else None) for i in range(1,6)]
    mats=m.resolve(['1','2','3','4','5'],USER,client=FakeClient(rows),index=m.Index(tmp_path/'index'))['items']
    response=vs.start_job({'urls':[r['video_url'] for r in mats],'materials':mats,'owner_user_id':2})
    def mock_engine(cmd,*,env,output_path,**kwargs):
        # No video is fetched and no model is used; real report writer is exercised.
        assert Path(env['DRAMA_MATERIALS_FILE']).is_file()
        monkeypatch.setenv('DRAMA_MATERIALS_FILE',env['DRAMA_MATERIALS_FILE'])
        runner.write_excel([dict(path=r['video_url'],file='cdn-hash.mp4',status='正常',review_status='completed',review_version=env['DRAMA_REVIEW_VERSION'],pip_found=False,pip_corner='',continued_found=True,continued_text='',error='') for r in reversed(mats)],output_path)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(vs,'_run_runner_process',mock_engine)
    vs._run_job_thread(*jobs[0])
    update=next(args for query,args in sql if 'SET status=%s, report_paths_json' in query)
    assert update[0]=='success';reports=json.loads(update[1]);assert len(reports)==1 and Path(reports[0]).is_file()
    rowdata={'job_id':response['job_id'],'status':'success','video_count':5,'report_paths_json':update[1],'owner_user_id':2,'artifact_dir':response['artifact_dir'],'options_json':sql[0][1][5]}
    monkeypatch.setattr(vs,'fetchone',lambda *a:rowdata)
    preview=vs.preview_report(response['job_id'],idx=0,sheet=0,limit=100)
    ids=[r[preview['headers'].index('Local ID')] for r in preview['rows']]
    assert ids==['5','4','3','2','1']
    app=FastAPI();app.include_router(vr.router,prefix='/api/tools/video-review')
    @app.middleware('http')
    async def user(req,call_next):req.state.user=USER;return await call_next(req)
    result=TestClient(app).get(f"/api/tools/video-review/jobs/{response['job_id']}/report?idx=0")
    assert result.status_code==200 and result.content[:2]==b'PK'
    assert len(result.content)==Path(reports[0]).stat().st_size
    assert not Path(response['artifact_dir']).exists()


def test_live_xmp_api_ids_are_serialized_as_int64_not_strings(monkeypatch):
    """Regression: real XMP rejects user_material_id=["123"], accepts [123]."""
    client = XmpClient(client_id="offline-test", client_secret="offline-secret")
    seen = {}
    def fake_post(path, body):
        seen["path"], seen["body"] = path, body
        return {"code": 0, "data": [row(123)]}
    monkeypatch.setattr(client, "post", fake_post)
    records = client.list_materials_page(user_material_id=["123", 124], page=1, page_size=100)
    assert len(records) == 1
    assert seen["body"]["user_material_id"] == [123, 124]
    assert all(isinstance(x, int) for x in seen["body"]["user_material_id"])
    with pytest.raises(XmpApiError, match="Local ID"):
        client.list_materials_page(user_material_id=["123bad"])


def test_catalog_live_check_marks_only_forced_official_ready_as_active(monkeypatch):
    from backend.plugins.tools_xmp_creative import catalog_routes, materials
    observed = {}
    def fake_official(request, ids, *, force=False, urls=False):
        observed["ids"], observed["force"] = ids, force
        return {"items": [
            {"local_id": "1", "url_status": "ready", "metadata_source": "xmp_api"},
            {"local_id": "2", "url_status": "missing", "error": "not_found_or_forbidden"},
            {"local_id": "3", "url_status": "missing", "error": "api_unavailable"},
        ]}
    monkeypatch.setattr(materials, "request_query", fake_official)
    request = SimpleNamespace(state=SimpleNamespace(user=USER))
    result = catalog_routes.check_live(
        catalog_routes.LiveCatalogCheckBody(local_ids=["1", "2", "3"]), request,
    )
    assert result["checked"] == 3 and observed == {
        "ids": ["1", "2", "3"], "force": True,
    }
    assert [r["status"] for r in result["items"]] == [
        "active", "missing_or_forbidden", "unavailable",
    ]


def test_catalog_live_check_fails_closed_without_central_api(monkeypatch):
    from backend.plugins.tools_xmp_creative import catalog_routes, materials
    def unavailable(*args, **kwargs):
        raise HTTPException(503, "XMP素材服务未在此客户端配置")
    monkeypatch.setattr(materials, "request_query", unavailable)
    request = SimpleNamespace(state=SimpleNamespace(user=USER))
    with pytest.raises(HTTPException) as e:
        catalog_routes.check_live(
            catalog_routes.LiveCatalogCheckBody(local_ids=["1"]), request,
        )
    assert e.value.status_code == 503
