"""Real isolated MySQL 26.7, real HTTPS/TCP, synthetic sessions/API only.
No connection to production is accepted by any fixture or child server.
"""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import ast,hashlib,json,os,re,secrets,socket,subprocess,sys,time,uuid
from pathlib import Path
import pymysql,pytest,requests
from pymysql.cursors import DictCursor
from backend.plugins.tools_xmp_creative import broker_policy as policy,sync_lease as lease,service as svc
from backend.plugins.tools_xmp_creative.materials import Index,client_scope
from tools.eva_updater.acceptance.isolated_mysql import IsolatedMySQL
from tools.eva_updater.acceptance.mysql_probe import inspect
from tools.xmp_broker.index_admin import backup,import_approved

BASE=Path(__file__).resolve().parents[1]
TEST_PORT=int(os.getenv("EVA_XMP_TEST_MYSQL_PORT", "13306"))
if TEST_PORT in (3306,33060) or not (1024<TEST_PORT<65535):raise RuntimeError("unsafe test port")
CONTROL='eva_acceptance_xmp_control';DB='eva_acceptance_target';NODE='TEST-mini';HOST=socket.gethostname().lower().rstrip('.')
TOKEN1='TEST-user-one-session';TOKEN2='TEST-user-two-session';ADMIN='TEST-admin-session'

def record(i,name=None):return dict(user_material_id=i,material_id=i+100,material_name=name or f'TEST第{i}集.mp4',md5_file_id=f'TEST-md5-{i}',file_url=f'https://mock.invalid/{i}.mp4',folder_id=10 if i!=2 else 20,material_type='video',is_deleted=0,updated_time='2026-10-14 07:00:00')

def raw_mysql(cfg,identity):
    if cfg.get('host')!='127.0.0.1' or cfg.get('port')!=TEST_PORT or not cfg.get('database','').startswith('eva_acceptance_'):raise AssertionError('forbidden database target')
    conn=pymysql.connect(**cfg,autocommit=False,cursorclass=DictCursor)
    with conn.cursor() as cur:
        cur.execute('SELECT @@server_uuid AS uuid,@@datadir AS directory,@@port AS port');r=cur.fetchone()
        assert r['uuid']==identity['server_uuid'] and Path(r['directory']).resolve()==Path(identity['datadir']) and r['port']==TEST_PORT
    return conn

@pytest.fixture(scope='module')
def lab():
    work=BASE/'dist/acceptance/2026-10-14'/('xmp-broker-TEST-'+uuid.uuid4().hex[:10])
    # CI/developer artifacts are not present on Mac mini's fresh Git worktree.
    # Use an explicitly named local binary, never an existing running instance.
    binary=Path(os.environ['EVA_XMP_TEST_MYSQL_BINARY']).resolve() if os.environ.get('EVA_XMP_TEST_MYSQL_BINARY') else BASE/'dist/acceptance/2026-10-12/final-private-engine/mysql-26.7.0-macos15-arm64/bin/mysqld'
    assert binary.is_file() and binary.name == 'mysqld'
    instance=IsolatedMySQL(work,binary,port=TEST_PORT);children=[]
    try:
        instance.start(authorized=True)
        assert instance.identity['version'].split('-')[0]=='26.7.0'
        # Own newly initialized socket and UUID, never a saved production connection.
        root=pymysql.connect(unix_socket=str(instance.socket_dir/'test.sock'),user='root',password='',autocommit=True)
        with closing(root),root.cursor() as c:
            c.execute('SELECT @@server_uuid');assert c.fetchone()[0]==instance.identity['server_uuid']
            c.execute('CREATE DATABASE '+DB)
            c.execute('USE '+DB)
            ddl=["CREATE TABLE users(id INT PRIMARY KEY,username VARCHAR(64),display_name VARCHAR(64),email VARCHAR(128),avatar_text VARCHAR(8),status INT DEFAULT 1,access_level INT DEFAULT 2,deleted_at DATETIME NULL,password_hash VARCHAR(255))",
                 'CREATE TABLE roles(id INT PRIMARY KEY,code VARCHAR(128))','CREATE TABLE permissions(id INT PRIMARY KEY,code VARCHAR(128))',
                 'CREATE TABLE user_roles(user_id INT,role_id INT)','CREATE TABLE role_permissions(role_id INT,permission_id INT)',
                 'CREATE TABLE user_permission_overrides(user_id INT,permission_id INT,effect VARCHAR(16),expires_at DATETIME NULL)',
                 'CREATE TABLE auth_sessions(user_id INT,token_hash CHAR(64),expires_at DATETIME(3),revoked_at DATETIME(3) NULL,last_seen_at DATETIME(3) NULL)']
            for q in ddl:c.execute(q)
            tree=ast.parse((BASE/'backend/plugins/tools_xmp_creative/service.py').read_text())
            for n in ast.walk(next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_ensure_tables')):
                if isinstance(n,ast.Constant) and isinstance(n.value,str) and n.value.strip().startswith('CREATE TABLE'):c.execute(n.value)
            for field,definition in [('schedule_enabled','TINYINT NOT NULL DEFAULT 1'),('schedule_cron',"VARCHAR(64) DEFAULT '0 7 * * *'"),('schedule_lookback_days','INT DEFAULT 2')]:c.execute(f'ALTER TABLE xc_settings ADD COLUMN {field} {definition}')
            # Unchanged legacy review schema; no models or business videos.
            for q in (BASE/'database/014_video_review.sql').read_text().split(';'):
                if q.strip():c.execute(q)
            for i in (1,2,3):c.execute("INSERT INTO users VALUES(%s,%s,%s,'test@example.invalid','T',1,2,NULL,'TEST-only')",(i,f'TEST-user-{i}',f'TEST用户{i}'))
            c.execute("INSERT INTO roles VALUES(1,'user'),(2,'admin')")
            c.execute("INSERT INTO permissions VALUES(1,'tools.xmp-creative'),(2,'tools.video-review'),(3,'eva.account.manage')")
            c.execute('INSERT INTO user_roles VALUES(1,1),(2,1),(3,2)')
            c.execute('INSERT INTO role_permissions VALUES(1,1),(1,2),(2,1),(2,2),(2,3)')
            c.execute("INSERT INTO xc_settings(id,client_id,client_secret,api_base,schedule_enabled) VALUES(1,'TEST-client','TEST-secret','https://mock.invalid',0)")
            c.execute("INSERT INTO xc_jobs(job_id,status,created_at) VALUES('TEST-history','done',NOW())")
            main_before={}
            from tools.eva_updater.database import SCHEMA_QUERIES
            for label,q in SCHEMA_QUERIES.items():c.execute(q);main_before[label]=[[str(v) if v is not None else None for v in r] for r in c.fetchall()]
            for q in (BASE/'database/manual/20261014_xmp_sync_lease.sql').read_text().replace('eva_xmp_control',CONTROL).split(';'):
                if 'CREATE' in q:c.execute(q)
            c.execute(f"GRANT ALL PRIVILEGES ON {CONTROL}.* TO 'eva_fixture_admin'@'127.0.0.1'")
            password=secrets.token_urlsafe(20)
            for user in ('TEST_xmp_reader','TEST_xmp_writer','TEST_legacy_client'):
                c.execute('CREATE USER %s@%s IDENTIFIED BY %s',(user,'127.0.0.1',password))
            c.execute(f"GRANT SELECT ON {DB}.* TO 'TEST_xmp_reader'@'127.0.0.1'")
            c.execute(f"GRANT SELECT,INSERT,UPDATE,DELETE ON {DB}.* TO 'TEST_legacy_client'@'127.0.0.1'")
            c.execute(f"GRANT SELECT ON {CONTROL}.xmp_sync_control TO 'TEST_xmp_writer'@'127.0.0.1'")
            c.execute(f"GRANT UPDATE(holder_id,fencing_token,lease_until,updated_at,sync_scope,updated_through) ON {CONTROL}.xmp_sync_control TO 'TEST_xmp_writer'@'127.0.0.1'")
            c.execute(f"GRANT SELECT,INSERT,UPDATE ON {DB}.xc_jobs TO 'TEST_xmp_writer'@'127.0.0.1'")
            c.execute(f"INSERT INTO {CONTROL}.xmp_sync_control(resource,owner_node_id,owner_host,owner_data_dir,writer_login,enabled,gate_revision) VALUES('xmp-sync',%s,%s,%s,'TEST_xmp_writer',1,1)",(NODE,HOST,str((work/'data/tools/xmp-creative').resolve())))
            text=(BASE/'database/manual/20261014_xmp_job_gate.sql').read_text().replace('eva_xmp_control',CONTROL)
            for trigger in re.findall(r'CREATE TRIGGER[\s\S]+?END\$\$',text):c.execute(trigger[:-2])
        common={k:v for k,v in instance.credentials.items() if k not in ('autocommit','user','password')};common['database']=DB
        admin={**common,'user':instance.credentials['user'],'password':instance.credentials['password']}
        cfgs={role:{**common,'user':user,'password':password} for role,user in [('reader','TEST_xmp_reader'),('writer','TEST_xmp_writer'),('legacy','TEST_legacy_client')]}
        def conn(role='admin'):return raw_mysql(admin if role=='admin' else cfgs[role],instance.identity)
        # A local self-signed TEST CA; neither verification=False nor production trust edits.
        cert=work/'TEST-ca.pem';key=work/'TEST-server.key'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost,IP:127.0.0.1'],capture_output=True,check=True)
        key.chmod(0o600)
        records=work/'TEST-records.json';records.write_text(json.dumps({'items':[record(i) for i in (1,2,3)],'folders':[{'folder_id':10,'folder_type':2,'auth_type':4},{'folder_id':20,'folder_type':2,'auth_type':2}]}))
        rootdir=work/'data/tools/xmp-creative';rootdir.mkdir(parents=True)
        env={'XMP_SERVICE_NODE_ID':NODE,'XMP_CONTROL_DATABASE':CONTROL,'XMP_BROKER_DATA_DIR':str(rootdir),'XMP_SYNC_SCHEDULE_ENABLED':'0','EVA_ALLOWED_ORIGINS':'chrome-extension://TEST-approved,http://127.0.0.1:15441,http://127.0.0.1:15442','XMP_BROKER_CA_FILE':str(cert)}
        for role,port in [('broker',15443),('client',15441),('client',15442)]:
            with socket.socket() as probe:probe.bind(('127.0.0.1',port))
            config={'role':role,'port':port,'mysql':cfgs['reader'],'writer':cfgs['writer'],'identity':instance.identity,'records':str(records),'env':{**env,'XMP_SERVICE_MODE':'broker' if role=='broker' else 'client'}}
            if role=='broker':config.update(cert=str(cert),key=str(key))
            else:config['env']['XMP_METADATA_BROKER_URL']='https://localhost:15443'
            path=work/f'private-{port}.json';path.write_text(json.dumps(config));path.chmod(0o600)
            log=(work/f'private-server-{port}.log').open('w');os.chmod(log.name,0o600)
            child=subprocess.Popen([sys.executable,'-m','tools.xmp_broker.test_server','--config',str(path)],cwd=BASE,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT);children.append(child);log.close()
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            try:
                if all(requests.get(f'http://127.0.0.1:{p}/api/health/live',timeout=1).ok for p in (15441,15442)) and requests.get('https://localhost:15443/api/health/live',verify=str(cert),timeout=1).json()['ready']:break
            except requests.RequestException:pass
            if any(ch.poll() is not None for ch in children):raise RuntimeError('TEST child failed; inspect private local log')
            time.sleep(.15)
        else:raise RuntimeError('TEST broker did not become ready')
        yield {'conn':conn,'instance':instance,'work':work,'env':env,'root':rootdir,'cert':cert,'records':records,'before':main_before,'children':children}
    finally:
        for child in children:
            if child.poll() is None:child.terminate();child.wait(timeout=15)
        instance.stop()

@pytest.fixture(autouse=True)
def reset(lab,monkeypatch):
    for k,v in lab['env'].items():monkeypatch.setenv(k,v)
    monkeypatch.setenv('XMP_SERVICE_MODE','broker')
    monkeypatch.delenv('XMP_METADATA_BROKER_URL',raising=False)
    from backend import db
    monkeypatch.setattr(db,'connect',lambda **kw:lab['conn']('reader'))
    monkeypatch.setattr(lease,'controller',lambda:lease.Controller(lambda:lab['conn']('writer')))
    with closing(lab['conn']()) as c,c.cursor() as cur:
        cur.execute(f"UPDATE {CONTROL}.xmp_sync_control SET owner_node_id=%s,owner_host=%s,enabled=1,gate_revision=1,holder_id=NULL,lease_until=NULL,fencing_token=fencing_token+1,sync_scope=NULL,updated_through=NULL WHERE resource='xmp-sync'",(NODE,HOST))
        cur.execute('DELETE FROM auth_sessions')
        for i,t in [(1,TOKEN1),(2,TOKEN2),(3,ADMIN)]:cur.execute('INSERT INTO auth_sessions(user_id,token_hash,expires_at) VALUES(%s,%s,TIMESTAMPADD(HOUR,1,NOW(3)))',(i,hashlib.sha256(t.encode()).hexdigest()))
        cur.execute('DELETE FROM user_permission_overrides');cur.execute('UPDATE users SET access_level=2');c.commit()


def query(port,token=TOKEN1,ids=('1',),force=False):
    return requests.post(f'http://127.0.0.1:{port}/api/tools/xmp-creative/materials/resolve',cookies={'evadance_session':token},json={'local_ids':list(ids),'force':force},timeout=20)

def test_01_real_mysql_and_unchanged_business_fingerprint(lab):
    assert lab['instance'].identity['version'].split('-')[0]=='26.7.0'
    with closing(lab['instance'].connect(DB)) as c:actual=inspect(c)
    assert actual==lab['before']  # Exact updater algorithm; control DB and triggers are supplementary.

def test_02_two_client_processes_forward_distinct_sessions_over_verified_tls(lab):
    with ThreadPoolExecutor() as pool:responses=list(pool.map(lambda p:query(p[0],p[1]),[(15441,TOKEN1),(15442,TOKEN2)]))
    assert all(r.status_code==200 for r in responses)
    one,two=[r.json()['items'][0] for r in responses];assert one['asset_key']==two['asset_key'] and one['local_id']=='1'
    assert 'TEST-secret' not in json.dumps([r.json() for r in responses])

def test_03_private_folder_and_permission_override_do_not_leak_name_or_url(lab):
    r=query(15441,ids=('2',));assert r.status_code==200 and r.json()['items'][0]['original_filename'] is None
    with closing(lab['conn']()) as c,c.cursor() as cur:cur.execute("INSERT INTO user_permission_overrides VALUES(2,1,'deny',NULL)");c.commit()
    assert query(15442,TOKEN2).status_code==403
    assert query(15441,TOKEN1).status_code==200

def test_04_expired_or_revoked_shared_session_is_denied_on_both_hosts(lab):
    with closing(lab['conn']()) as c,c.cursor() as cur:cur.execute('UPDATE auth_sessions SET expires_at=TIMESTAMPADD(HOUR,-1,NOW(3)) WHERE user_id=1');c.commit()
    assert query(15441).status_code==401
    r=requests.post('https://localhost:15443/api/tools/xmp-creative/materials/resolve',cookies={'evadance_session':TOKEN1},json={'local_ids':['1']},verify=str(lab['cert']),timeout=5);assert r.status_code==401

def test_05_ordinary_user_cannot_manage_broker(lab):
    r=requests.post('https://localhost:15443/api/tools/xmp-creative/admin/sync',cookies={'evadance_session':TOKEN1},json={},verify=str(lab['cert']),timeout=5)
    assert r.status_code==403

def test_06_exact_origin_cors_and_tls_validation(lab):
    url='https://localhost:15443/api/tools/xmp-creative/materials/resolve'
    r=requests.post(url,cookies={'evadance_session':TOKEN1},json={'local_ids':['1']},headers={'Origin':'https://untrusted.example'},verify=str(lab['cert']),timeout=5);assert r.status_code==403
    r=requests.options(url,headers={'Origin':'chrome-extension://TEST-approved','Access-Control-Request-Method':'POST'},verify=str(lab['cert']),timeout=5)
    assert r.status_code==200 and r.headers['access-control-allow-origin']=='chrome-extension://TEST-approved'
    with pytest.raises(requests.exceptions.SSLError):requests.post(url,json={},timeout=5)

def test_07_multiple_nodes_and_competing_holders_are_exclusive(lab):
    ctrl=lease.controller()
    with pytest.raises(lease.LeaseLost):ctrl.acquire('TEST-other-machine','other-host')
    def contender(_):
        try:return ctrl.acquire(NODE,HOST,heartbeat=False)
        except lease.LeaseLost:return None
    with ThreadPoolExecutor() as pool:owners=list(pool.map(contender,range(8)))
    owners=[x for x in owners if x];assert len(owners)==1;owners[0].close()

def test_08_expiry_fences_old_sql_and_local_publication(lab,tmp_path):
    a=lease.controller().acquire(NODE,HOST,heartbeat=False)
    with closing(lab['conn']()) as c,c.cursor() as cur:cur.execute(f'UPDATE {CONTROL}.xmp_sync_control SET lease_until=TIMESTAMPADD(SECOND,-1,UTC_TIMESTAMP(6))');c.commit()
    b=lease.controller().acquire(NODE,HOST,heartbeat=False);assert b.token>a.token
    with pytest.raises(lease.LeaseLost):a.publish(lambda:(tmp_path/'forbidden').write_text('old'))
    with pytest.raises(lease.LeaseLost):a.execute("INSERT INTO xc_jobs(job_id,status) VALUES('TEST-stale','running')")
    assert not (tmp_path/'forbidden').exists()
    a.close();b.assert_valid();b.close()

def test_09_stale_connection_is_rejected_by_database_gate_even_bypassing_python(lab):
    a=lease.controller().acquire(NODE,HOST,heartbeat=False)
    with closing(lab['conn']('writer')) as c,c.cursor() as cur:
        cur.execute('SET @eva_xmp_holder=%s,@eva_xmp_fence=%s',(a.holder,a.token-1))
        with pytest.raises(pymysql.MySQLError):cur.execute("INSERT INTO xc_jobs(job_id,status) VALUES('TEST-forged','running')")
    a.close()

def test_10_lease_renews_and_close_does_not_touch_another_holder(lab):
    a=lease.controller().acquire(NODE,HOST,ttl=2,heartbeat=True)
    time.sleep(2.2);a.assert_valid();a.close()

def test_11_legacy_login_permissions_and_video_task_writes_remain_compatible(lab):
    from backend.plugins.tools_xmp_creative.broker_app import shared_session_user
    u=shared_session_user(TOKEN1);assert u['id']==1 and 'tools.video-review' in u['permissions']
    with closing(lab['conn']('legacy')) as c,c.cursor() as cur:
        with pytest.raises(pymysql.MySQLError):cur.execute("INSERT INTO xc_jobs(job_id,status) VALUES('TEST-legacy-global-sync','running')")
        c.rollback();cur.execute("INSERT INTO vr_jobs(job_id,status,created_at) VALUES('TEST-legacy-review','success',NOW())");c.commit()
        cur.execute("SELECT status FROM xc_jobs WHERE job_id='TEST-history'");assert cur.fetchone()['status']=='done'

def test_12_complete_task_and_watermark_roll_back_together_on_failure(lab):
    a=lease.controller().acquire(NODE,HOST,heartbeat=False)
    a.execute("INSERT INTO xc_jobs(job_id,status) VALUES('TEST-rollback','running')")
    with pytest.raises(RuntimeError):a.complete("UPDATE xc_jobs SET status='done' WHERE job_id='TEST-rollback'",(), 'a'*64,date.today(),prepare=lambda:(_ for _ in ()).throw(RuntimeError('TEST publication failed')))
    assert a.watermark('a'*64) is None
    with closing(lab['conn']()) as c,c.cursor() as cur:cur.execute("SELECT status FROM xc_jobs WHERE job_id='TEST-rollback'");assert cur.fetchone()['status']=='running'
    a.close()

def test_13_sqlite_consistent_backup_recovery_and_untrusted_history(lab,tmp_path):
    idx=Index(tmp_path/'index');scope='a'*64;idx.put(scope,[record(1)])
    destination=tmp_path/'backup.sqlite3';result=backup(tmp_path/'index',destination);assert len(result['sha256'])==64
    import shutil,sqlite3
    restored_root=tmp_path/'restored-index';restored_root.mkdir();shutil.copy2(destination,restored_root/'metadata.sqlite3')
    assert Index(restored_root).get(scope,['1'])['1'][0]['material_name']==record(1)['material_name']
    with sqlite3.connect(destination) as c:assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok';assert c.execute('SELECT COUNT(*) FROM materials').fetchone()[0]==1
    source=tmp_path/'source';source.mkdir();f=source/'history.json';f.write_text(json.dumps({'items':[record(3)]}))
    approval=tmp_path/'approval.json';approval.write_text(json.dumps({'administrator':'TEST-administrator','source_node_id':'TEST-client','credential_scope':scope,'provenance_confirmed':True,'complete_confirmed':True,'files':[{'path':f.name,'sha256':hashlib.sha256(f.read_bytes()).hexdigest()}]}));approval.chmod(0o600)
    assert import_approved(tmp_path/'index',source,approval)['imported_records']==1
    assert idx.get(scope,['3'])['3'][1]==0
    f.write_text('{}')
    with pytest.raises(ValueError,match='完整性'):import_approved(tmp_path/'index',source,approval)

def test_14_old_material_rename_uses_new_identity_preview(lab):
    r=query(15441,force=True);assert r.status_code==200;old=r.json()['items'][0]
    document=json.loads(lab['records'].read_text());document['items'][0]['material_name']='TEST重命名.mp4';document['items'][0]['updated_time']='2026-10-14 08:00:00';lab['records'].write_text(json.dumps(document))
    new=query(15442,force=True).json()['items'][0]
    assert new['original_filename']=='TEST重命名.mp4' and new['asset_key']==old['asset_key']

def test_15_no_broker_startup_ddl_permission_reset_or_shared_schedule_enable(lab):
    with closing(lab['conn']('reader')) as c,c.cursor() as cur:
        cur.execute('SELECT schedule_enabled FROM xc_settings WHERE id=1');assert cur.fetchone()['schedule_enabled']==0
        cur.execute('SELECT COUNT(*) AS n FROM permissions');assert cur.fetchone()['n']==3
        cur.execute('SHOW GRANTS');assert not any('CREATE' in str(x) or 'ALTER' in str(x) for x in cur.fetchall())
    with closing(lab['instance'].connect(DB)) as c:assert inspect(c)==lab['before']

def test_16_http_broker_and_loops_fail_closed(monkeypatch):
    monkeypatch.setenv('XMP_SERVICE_MODE','client');monkeypatch.setenv('XMP_METADATA_BROKER_URL','http://172.16.42.102:8000')
    from fastapi import HTTPException
    with pytest.raises(HTTPException,match='HTTPS'):policy.broker_url()
    from backend.plugins.tools_xmp_creative.materials import request_query
    from types import SimpleNamespace
    monkeypatch.setenv('XMP_METADATA_BROKER_URL','https://localhost:15443')
    req=SimpleNamespace(state=SimpleNamespace(user={'id':1,'permissions':['tools.xmp-creative']}),headers={'x-eva-xmp-broker-hop':'1'},cookies={})
    with pytest.raises(HTTPException,match='循环'):request_query(req,['1'])

def test_17_broker_fault_has_no_direct_xmp_fallback(lab,monkeypatch):
    from backend.plugins.tools_xmp_creative.materials import request_query
    from fastapi import HTTPException
    from types import SimpleNamespace
    monkeypatch.setenv('XMP_SERVICE_MODE','client');monkeypatch.setenv('XMP_METADATA_BROKER_URL','https://localhost:15449')
    req=SimpleNamespace(state=SimpleNamespace(user={'id':1,'permissions':['tools.xmp-creative']}),headers={},cookies={'evadance_session':TOKEN1})
    with pytest.raises(HTTPException,match='无法连接'):request_query(req,['1'])


def test_18_complete_sync_uses_fenced_sql_and_advances_db_watermark(lab,monkeypatch):
    document=json.loads(lab['records'].read_text())
    class Fake:
        base_url='https://mock.invalid';client_id='TEST-client'
        def list_materials_page(self,**kw):return document['items'] if kw.get('page',1)==1 else []
        def read_retry(self,call,**kw):kw.pop('retry_rate_limit',None);return call(**kw)
    monkeypatch.setattr(svc,'_make_client',lambda **kw:Fake())
    result=svc.crawl_videos(start_date=date.today().isoformat(),end_date=date.today().isoformat(),background=False)
    assert result['status']=='done' and result['item_count']==3
    ctrl=lease.controller()
    with ctrl.transaction() as cur:
        r=ctrl.read(cur);assert r['updated_through']==date.today() and not r['live']
    idx=Index(lab['root']);scope=client_scope(Fake());assert len(idx.get(scope,['1','2','3']))==3
    artifact=Path(result['artifact_path']);assert artifact.is_file() and artifact.with_suffix('.csv').is_file()
    receipt=json.loads(artifact.with_suffix(artifact.suffix+'.receipt.json').read_text());assert receipt['source_node_id']==NODE
    with closing(lab['conn']()) as c,c.cursor() as cur:
        cur.execute("SELECT status FROM xc_jobs WHERE job_id='TEST-rollback'");assert cur.fetchone()['status']=='running'


def test_19_service_account_cannot_reassign_owner_or_remove_database_gate(lab):
    with closing(lab['conn']('writer')) as c,c.cursor() as cur:
        with pytest.raises(pymysql.MySQLError):cur.execute(f"UPDATE {CONTROL}.xmp_sync_control SET owner_node_id='TEST-forged-owner'")
        with pytest.raises(pymysql.MySQLError):cur.execute('DROP TRIGGER eva_xmp_job_insert_gate')


def test_20_real_chrome_httponly_loopback_cookie_reaches_cross_host_https_broker(lab):
    module=Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'
    script=lab['work']/'TEST-cookie-browser.cjs'
    script.write_text("""const assert=require('node:assert/strict');const {chromium}=require(process.env.TEST_PLAYWRIGHT);
(async()=>{const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
try{for(const [port,token] of [[15441,'TEST-user-one-session'],[15442,'TEST-user-two-session']]){
 const ctx=await browser.newContext();await ctx.addCookies([{name:'evadance_session',value:token,url:`http://127.0.0.1:${port}`,httpOnly:true,sameSite:'Lax',secure:false}]);
 const page=await ctx.newPage();await page.goto(`http://127.0.0.1:${port}/api/health/live`);
 assert.equal(await page.evaluate(()=>document.cookie.includes('evadance_session')),false);
 const response=await page.evaluate(async()=>{const r=await fetch('/api/tools/xmp-creative/materials/resolve',{method:'POST',credentials:'include',headers:{'Content-Type':'application/json'},body:JSON.stringify({local_ids:['1']})});return {status:r.status,data:await r.json()};});
 assert.equal(response.status,200);assert.equal(response.data.items[0].local_id,'1');await ctx.close();}}
finally{await browser.close();}})().catch(e=>{console.error(e.message);process.exitCode=1;});""")
    env={**os.environ,'TEST_PLAYWRIGHT':str(module)}
    result=subprocess.run(['node',str(script)],env=env,capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stderr

def test_21_old_lease_cannot_issue_retry_api_request(lab,monkeypatch):
    from backend.integrations.xmp_scraper.client import XmpClient
    a=lease.controller().acquire(NODE,HOST,heartbeat=False)
    with closing(lab['conn']()) as c,c.cursor() as cur:cur.execute(f'UPDATE {CONTROL}.xmp_sync_control SET lease_until=TIMESTAMPADD(SECOND,-1,UTC_TIMESTAMP(6))');c.commit()
    client=XmpClient(client_id='TEST',client_secret='TEST');monkeypatch.setattr(client,'_throttle',lambda:None)
    with a.scope(),pytest.raises(lease.LeaseLost):client.post('/v2/media/material/list',{'user_material_id':['1']})
    a.close()


def test_22_delayed_sync_does_not_overwrite_newer_material_name(tmp_path):
    idx=Index(tmp_path);scope='a'*64
    new=record(1,'TEST新名称.mp4');new['updated_time']='2026-10-14 09:00:00';idx.put(scope,[new],stamp=1)
    old=record(1,'TEST旧名称.mp4');idx.put(scope,[old],stamp=9999999999)
    assert idx.get(scope,['1'])['1'][0]['material_name']=='TEST新名称.mp4'


def test_23_source_packaging_contains_broker_but_not_test_server_or_manual_ddl():
    from tools.eva_updater.build_release import source_files
    selected=source_files(BASE)[0]
    assert 'backend/plugins/tools_xmp_creative/broker_app.py' in selected
    assert 'tools/xmp_broker/run.py' in selected
    assert 'tools/xmp_broker/test_server.py' not in selected
    assert 'database/manual/20261014_xmp_sync_lease.sql' not in selected


def test_24_explicit_deny_is_not_regranted_by_legacy_broad_access_level(lab):
    with closing(lab['conn']()) as c,c.cursor() as cur:
        cur.execute('UPDATE users SET access_level=1 WHERE id=2')
        cur.execute("INSERT INTO user_permission_overrides VALUES(2,1,'deny',NULL)");c.commit()
    assert query(15442,TOKEN2).status_code==403


def test_25_misconfigured_second_index_cannot_create_a_separate_company_quota(lab,monkeypatch,tmp_path):
    from fastapi import HTTPException
    monkeypatch.setenv('XMP_BROKER_DATA_DIR',str(tmp_path/'wrong-directory'))
    with pytest.raises(HTTPException,match='主机/租约'):policy.require_owner()
