"""Targeted integration on metadata-cloned production structure, synthetic rows only.

Reuses existing safety-pinned MySQL and HTTP harness; never connects production.
The two views remain part of the full V1 fingerprint. Test view DEFINER uses the
local fixture account; no production account is created. V1 excludes definers.
"""
from __future__ import annotations
import argparse
import re
import unittest
from pathlib import Path
from unittest.mock import patch
from ..common import UpdateError, read_json, write_json
from ..database import schema_digest
from . import real_integration as base
from .isolated_mysql import IsolatedMySQL

METADATA = None
MYSQLD = Path('/opt/homebrew/opt/mysql@8.4/bin/mysqld')
PRODUCTION_SNAPSHOT = None


def cloned_schema(root, output):
    # Both old/new isolated schema inventories are the actual production snapshot.
    # Apps still use the target database together, as in the original harness.
    records = read_json(METADATA/'create-metadata.json')
    inventory = read_json(METADATA/'inventory.json')
    pending = {r[0]: records[r[0]] for r in inventory['tables'] if r[1] == 'BASE TABLE'}
    ddl = []
    while pending:
        progress = False
        for name, statement in list(pending.items()):
            references = set(re.findall(r'REFERENCES\s+`([^`]+)`', statement, re.I)) - {name}
            if references & pending.keys(): continue
            if not statement.startswith('CREATE TABLE `'+name+'`') or ';' in statement:
                raise UpdateError('Unexpected CREATE metadata; manual review required')
            # Table sequence is data, not schema. Never reproduce production counters.
            statement = re.sub(r' AUTO_INCREMENT=\d+', '', statement)
            ddl.append(statement); del pending[name]; progress = True
        if not progress: raise UpdateError('FK dependency cycle: review required, constraints stay enabled')
    for name, kind, *_ in inventory['tables']:
        if kind != 'VIEW': continue
        statement = records[name]
        if ';' in statement or ' VIEW `'+name+'` AS select ' not in statement:
            raise UpdateError('Unexpected view definition')
        statement = re.sub(r'DEFINER=`[^`]+`@`[^`]+` ', '', statement)
        ddl.append(statement)
    output.write_text('-- TEST ONLY: authorized metadata clone, no production rows.\n'+';\n\n'.join(ddl)+';\n')
    output.chmod(0o600)
    return ddl


class ProductionStructureIntegration(base.RealDatabaseIntegration):
    @classmethod
    def setUpClass(cls):
        with patch.object(base, 'prepare_schema', cloned_schema), patch.object(base, 'IsolatedMySQL', lambda work, _binary: IsolatedMySQL(work, MYSQLD)):
            super().setUpClass()
        metadata=read_json(METADATA/'metadata-summary.json')
        cls.report.update(scope='Production metadata clone on MySQL '+cls.instance.identity['version']+'; old/new safe clients; synthetic rows',
                          production_metadata=metadata,
                          production_schema_sha256=schema_digest(read_json(METADATA/'inventory.json')),
                          production_schema_match=cls.schema==schema_digest(read_json(METADATA/'inventory.json')),
                          engine_version_match=cls.instance.identity['version'].split('-')[0]==metadata['version_function'], production_business_access=False)

    def test_01_real_mysql_identity_and_schema(self):
        actual=self.get_inventory(); expected=read_json(METADATA/'inventory.json')
        self.check(actual == expected, 'Full V1 metadata including views must match, without normalization')
        self.check(self.report['production_schema_match'], 'Production fingerprint exact match')
        self.check(len(actual['tables'])==52, '50 tables plus two views')
        self.check(self.api('user','/api/health/ready').json()['build_id']==self.release.manifest['build_id'], 'Frozen package identity')

    def test_24_common_field_types_defaults_indexes_and_collation(self):
        # Synthetic row inserted without these two fields proves actual server defaults.
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('INSERT INTO vr_settings(id) VALUES(2)')
                cur.execute('SELECT model_name FROM vr_settings WHERE id=2')
                self.check(cur.fetchone()[0]=='gemini-3.5-flash', 'Production model DDL default')
                cur.execute('DELETE FROM vr_settings WHERE id=2')
                cur.execute('INSERT INTO se_settings(id) VALUES(2)')
                cur.execute('SELECT asr_model FROM se_settings WHERE id=2')
                self.check(cur.fetchone()[0]=='whisper-1', 'Production ASR default')
                cur.execute('DELETE FROM se_settings WHERE id=2')
                cur.execute('SELECT column_map_json FROM da_sources')
                self.check(all(r[0] is None for r in cur.fetchall()), 'Additional nullable JSON column')
        self.check(self.api('user','/api/tools/data-analysis/sources').status_code==200,'Extra source column accepted by HTTP API')

    def test_29_collation_views_and_permission_overrides(self):
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 'TEST-É' COLLATE utf8mb4_unicode_ci = 'test-e' COLLATE utf8mb4_unicode_ci")
                self.check(cur.fetchone()[0]==1, 'Case/accent behavior of production collation')
                cur.execute("SELECT code FROM permissions WHERE code='TOOLS.XMP-CREATIVE'")
                # Query must accept the production collation regardless of this code's presence.
                cur.fetchall()
                cur.execute('SELECT user_id,permission_code FROM v_user_effective_permissions WHERE user_id=2')
                view_codes={r[1] for r in cur.fetchall()}
                new_codes=set(self.api('user','/api/auth/me').json()['user']['permissions'])
                self.check(view_codes==new_codes,'Production permission view vs backend synthetic grants')
                cur.execute('SELECT id,username FROM v_user_org_profile WHERE id=2')
                self.check(cur.fetchone()==(2,'testuser'), 'Extra org view remains readable on test clone')
                cur.execute("SELECT id FROM permissions WHERE code='tools.video-review'")
                row=cur.fetchone()
                if not row: raise UpdateError('Synthetic review permission missing')
                pid=row[0]
                cur.execute("UPDATE user_permission_overrides SET effect='deny' WHERE user_id=2 AND permission_id=%s",(pid,))
        try:
            for key in ('user','olduser'):
                self.check('tools.video-review' not in self.api(key,'/api/auth/me').json()['user']['permissions'],'Explicit deny works with Unicode collation '+key)
        finally:
            with self.db() as conn:
                with conn.cursor() as cur: cur.execute("UPDATE user_permission_overrides SET effect='allow' WHERE user_id=2 AND permission_id=%s",(pid,))

    def test_30_actual_indexes_and_foreign_keys(self):
        import pymysql
        with self.db() as conn:
            with conn.cursor() as cur:
                # Existing production FK still protects identity linkage.
                try: cur.execute("INSERT INTO auth_identity_links(user_id,source,subject) VALUES(999999,'TEST','TEST-missing-user')")
                except pymysql.MySQLError as exc: self.check(exc.args[0]==1452, 'Production identity FK enforcement')
                else: self.fail('Identity FK not enforced')
                cur.execute("SELECT id FROM da_sources WHERE code='satori_dash_117'"); sid=cur.fetchone()[0]
                cur.execute('EXPLAIN SELECT job_id FROM vr_jobs WHERE owner_user_id=2 ORDER BY created_at DESC LIMIT 10')
                self.report['review_owner_query_plan']=str(cur.fetchall())
                cur.execute('SELECT COUNT(*) FROM bi_satori_dash_117 WHERE source_id=%s',(sid,))
                self.check(cur.fetchone()[0]==0,'Data analysis queries work without the two test-only FKs')
        self.check(self.get_inventory()==read_json(METADATA/'inventory.json'), 'No indexes/FKs created at startup or runtime')

    def test_31_local_execution_and_foreign_report_boundaries(self):
        # Same host is used for the lab, but app roots and backend subprocesses are distinct.
        # Newly generated jobs must name the creating backend's own files, not a central host.
        owned_roots=set()
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT job_id,artifact_dir,report_paths_json FROM vr_jobs WHERE job_id NOT LIKE 'TEST-%' AND status='success'")
                rows=cur.fetchall()
                self.check(len(rows)==4,'Four prior real local/URL review batches')
                import json
                for _,artifact,reports in rows:
                    artifact=Path(artifact).resolve()
                    owner=next((kind for kind in ('old','new') if artifact.is_relative_to(self.roots[kind])),None)
                    self.check(owner is not None,'Artifact belongs to creating local backend')
                    owned_roots.add(owner)
                    for report in json.loads(reports):
                        path=Path(report).resolve()
                        self.check(path.is_relative_to(self.roots[owner]),'Report belongs to own backend project')
                        self.check(path.is_file(),'Own backend report exists')
                self.check(owned_roots=={'old','new'},'Both backend processes performed local review')
                cur.execute('INSERT INTO vr_jobs(job_id,status,report_paths_json,owner_user_id,created_at) VALUES(%s,%s,%s,2,NOW())',
                            ('TEST-foreign-host-report','success',json.dumps(['/Volumes/TEST-foreign-production/report-only-on-other-Mac.xlsx'])))
        for key in ('user','olduser'):
            self.check(self.api(key,'/api/tools/video-review/jobs/TEST-foreign-host-report').status_code==200,'Shared record readable '+key)
            self.check(self.api(key,'/api/tools/video-review/jobs/TEST-foreign-host-report/report').status_code==404,'Foreign missing report is not proxied or invented '+key)
        self.report['local_execution_verified']={'creating_backends':['old','new'],'real_ffmpeg_batches':4,
            'cloud_requests':'localhost vision protocol stub called by those local backend runners',
            'foreign_host_report_bytes_not_shared':True,'foreign_missing_file_http':404,
            'central_production_backend_invoked':False}

    def test_27_candidate2_recovery_settings_are_protected(self):
        before=len(self.children)
        try:super().test_27_candidate2_recovery_settings_are_protected()
        finally:
            # Its verified child has completed the sync; release the lab port for the
            # actual production-source reference test, without touching other apps.
            for child in self.children[before:]:
                if child.poll() is None:child.terminate();child.wait(timeout=15)

    def test_32_actual_production_source_via_safe_adapter(self):
        import shutil,subprocess,sys,os,json,time,requests
        if PRODUCTION_SNAPSHOT is None: self.skipTest('Explicit production source snapshot not provided')
        root=self.work/'apps/production-reference'
        shutil.copytree(PRODUCTION_SNAPSHOT,root)
        shutil.copy2(self.roots['new']/'.env',root/'.env')
        write_json(root/'config.yaml',{});(root/'.eva-updater').mkdir()
        before_auth=self.snapshot_auth();before_config=self.snapshot_config();before_schema=self.get_inventory()
        def security_snapshot():
            result={k:v for k,v in self.snapshot_auth().items() if k!='users'}
            with self.db() as conn:
                with conn.cursor() as cur:
                    cur.execute('SELECT * FROM users ORDER BY id')
                    fields=[x[0] for x in cur.description]
                    result['users']=[{k:str(v) for k,v in zip(fields,row) if k not in ('last_login_at','updated_at')} for row in cur.fetchall()]
            return result
        before_security=security_snapshot()
        log=self.work/'production-reference-private-runtime.log'
        env={'PATH':os.environ.get('PATH',''),'HOME':os.environ.get('HOME',''),'LANG':'en_US.UTF-8',
             'XDG_CACHE_HOME':str(self.work/'cache'),'PYTHONPATH':str(base.SOURCE),'PYTHONDONTWRITEBYTECODE':'1'}
        with log.open('w') as stream:
            log.chmod(0o600)
            child=subprocess.Popen([sys.executable,str(base.SOURCE/'tools/eva_updater/acceptance/runtime_harness.py'),
                '--work',str(self.work),'--root',str(root),'--port','13384','--schema-sha256',self.schema],
                cwd=root,env=env,stdout=stream,stderr=subprocess.STDOUT)
        self.children.append(child);session=requests.Session();session.trust_env=False
        endpoint='http://127.0.0.1:13384'
        try:
            self.wait_ready(13384,child)
            self.check(self.snapshot_auth()==before_auth and self.snapshot_config()==before_config,'Actual source startup leaves complete auth/config snapshots unchanged')
            response=session.post(endpoint+'/api/auth/login',json={'username':'testuser','password':self.password,'account_type':'user'},timeout=10)
            self.check(response.status_code==200,'Actual production source login via safe adapter')
            self.check(set(session.get(endpoint+'/api/auth/me',timeout=10).json()['user']['permissions'])==set(self.api('user','/api/auth/me').json()['user']['permissions']),'Actual production direct permission semantics')
            for module in ('video-review','xmp-creative'):
                response=session.get(endpoint+'/api/tools/'+module+'/settings',timeout=10)
                self.check(response.status_code==200,'Actual source shared '+module)
                self.check('TEST-team-vision-key' not in response.text and 'TEST-team-xmp-secret' not in response.text,'Actual source secrets masked')
                self.check(session.patch(endpoint+'/api/tools/'+module+'/settings',json={},timeout=10).status_code==403,'Actual source ordinary shared config denied')
            response=session.get(endpoint+'/api/tools/video-review/jobs/TEST-history/report',timeout=10)
            self.check(response.status_code==200 and response.content.startswith(b'PK'),'Actual source historical Excel download')
            response=session.post(endpoint+'/api/tools/xmp-creative/crawl',json={'folder_ids':[42]},timeout=10)
            self.check(response.status_code==200,'Actual source XMP mock submit');job=response.json()['job_id'];deadline=time.monotonic()+25
            while time.monotonic()<deadline:
                data=session.get(endpoint+'/api/tools/xmp-creative/jobs/'+job,timeout=10).json()
                if data.get('status') in ('done','error'):break
                time.sleep(.2)
            self.check(data.get('status')=='done','Actual source XMP mock complete')
            response=session.post(endpoint+'/api/tools/video-review/start',json={'inputs':[str(self.video)],
                'mode':'turbo','workers':1,'frame_workers':1,'blooper':False,'cncheck':False,'stylecheck':False,
                'contcheck':False,'violcheck':False},timeout=10)
            self.check(response.status_code==200,'Actual source real FFmpeg review submit')
            video_job=response.json()['job_id'];deadline=time.monotonic()+60
            while time.monotonic()<deadline:
                video=session.get(endpoint+'/api/tools/video-review/jobs/'+video_job,timeout=10).json()
                if video.get('status') in ('success','failed','cancelled'):break
                time.sleep(.2)
            self.check(video.get('status')=='success','Actual source real FFmpeg review completed')
            for reader in ('olduser','user'):
                self.check(self.api(reader,'/api/tools/video-review/jobs/'+video_job).status_code==200,'Other clients read actual source task')
                response=self.api(reader,'/api/tools/video-review/jobs/'+video_job+'/report')
                self.check(response.status_code==200 and response.content.startswith(b'PK'),'Other clients download actual source Excel')
            self.check(all(Path(p).resolve().is_relative_to(root) for p in video['report_paths']),'Actual production reference reports stay in isolated local root')
            self.check(security_snapshot()==before_security and self.snapshot_config()==before_config,'Actual source preserves auth policy and config; normal login timestamps may change')
            self.check(self.get_inventory()==before_schema,'Actual source no schema mutation')
            with self.db() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT status FROM vr_jobs WHERE job_id='TEST-other-running'")
                    self.check(cur.fetchone()[0]=='running','Actual source safe startup does not reap foreign running task')
            self.report['actual_production_source_safe_adapter_passed']=True
            self.report['actual_production_source_real_ffmpeg_batches']=1
        finally:
            session.close()
            if child.poll() is None:child.terminate();child.wait(timeout=15)
            audit=self.work/'production-reference-sql-audit.json'
            if audit.exists():
                counts=read_json(audit);self.report['production_reference_sql_audit']=counts
                self.report['production_reference_ddl_execute_count']=sum(counts.get('execute:'+v,0) for v in ('CREATE','ALTER','DROP','TRUNCATE'))

    def test_33_shared_schedule_enabled_without_client_replication(self):
        before=self.api('user','/api/tools/xmp-creative/settings').json()
        calls_before=len(self.stub.calls)
        response=self.api('admin','/api/tools/xmp-creative/settings','PATCH',{'schedule_enabled':True,'schedule_cron':'* * * * *'})
        self.check(response.status_code==200,'Admin shared schedule config remains writable through authorized API')
        try:
            data=self.api('user','/api/tools/xmp-creative/settings').json()
            self.check(data['schedule_enabled'] is True and data['schedule_cron']=='* * * * *','Shared enabled plan not disabled or overwritten')
            self.check(data.get('schedule_execution')=='administrator_instance','Client ownership policy visible')
            self.check(data.get('schedule',{}).get('registered') is False,'No local cron replica even when globally enabled')
            self.check(self.api('user','/api/health/ready').json().get('shared_schedules_local') is False,'Safe client scheduler policy active')
            self.check(len(self.stub.calls)==calls_before,'No unintended XMP/model request')
            self.report['shared_cron_replication_blocked']=True
        finally:self.api('admin','/api/tools/xmp-creative/settings','PATCH',{'schedule_enabled':before['schedule_enabled'],'schedule_cron':before['schedule_cron']})


    def test_34_expired_installed_approval_real_startup(self):
        """Synthetic attestation on TEST rows; packed runtime uses ordinary approval gate."""
        import subprocess,sys,os,time,requests
        from datetime import datetime,timedelta,timezone
        from ..common import sha256
        from ..database import validate_approval
        root=self.roots['new'];directory=root/'.eva-updater'
        before_config=self.snapshot_config();before_schema=self.get_inventory()
        fp=self.release.fingerprint;manifest=self.release.manifest
        now=datetime.now(timezone.utc);checked=now-timedelta(days=2)
        evidence=dict(fixture='TEST ONLY - synthetic historical approval, not production attestation',
                      real_mysql=True,acceptance_passed=True,production_schema_match=True,
                      release_fingerprint=fp,schema_sha256=self.schema,production_schema_sha256=self.schema)
        proof_path=directory/'db-validation.json';evidence_path=directory/'fixture.json'
        write_json(evidence_path,evidence)
        proof=dict(fixture='TEST ONLY',release_fingerprint=fp,schema_sha256=self.schema,
                   isolated_test_passed=True,administrator='TEST ONLY',administrator_confirmed=True,
                   evidence='.eva-updater/fixture.json',evidence_sha256=sha256(evidence_path),
                   issued_at=(now-timedelta(days=3)).isoformat(),expires_at=(now-timedelta(days=1)).isoformat())
        write_json(proof_path,proof)
        backup=directory/'backups/fixture-expired'
        write_json(directory/'installed-release.json',dict(manifest=manifest,release_fingerprint=fp))
        write_json(backup/'new-installed-release.json',dict(manifest=manifest,release_fingerprint=fp))
        receipt_path=directory/'compatibility-receipt.json'
        receipt=dict(format=1,root=str(root.resolve()),transaction_id='fixture-expired',release_fingerprint=fp,
                     schema_sha256=self.schema,approval_sha256=sha256(proof_path),validated_at=checked.isoformat())
        write_json(receipt_path,receipt)
        journal=dict(id='fixture-expired',root=str(root.resolve()),phase='committed',started=checked.timestamp()-60,
                     compatibility_receipt_sha256=sha256(receipt_path))
        write_json(backup/'transaction.json',journal)
        try:
            try: validate_approval(manifest,fp,root,{'schema_sha256':self.schema})
            except UpdateError: pass
            else: self.fail('Expired upgrade authorization must remain rejected')
            env={'PATH':os.environ.get('PATH',''),'HOME':os.environ.get('HOME',''),'LANG':'en_US.UTF-8',
                 'PYTHONPATH':str(base.SOURCE),'PYTHONDONTWRITEBYTECODE':'1','XDG_CACHE_HOME':str(self.work/'cache')}
            command=[sys.executable,str(base.SOURCE/'tools/eva_updater/acceptance/runtime_harness.py'),
                     '--work',str(self.work),'--root',str(root),'--port','13384','--schema-sha256',self.schema,'--installed-approval']
            for scenario in ('matching-committed','missing-receipt','rolled-back'):
                if scenario=='missing-receipt':receipt_path.unlink()
                if scenario=='rolled-back':
                    write_json(receipt_path,receipt);journal['phase']='rolled_back';write_json(backup/'transaction.json',journal)
                with (self.work/(scenario+'-private-runtime.log')).open('w') as stream:
                    child=subprocess.Popen(command,cwd=root,env=env,stdout=stream,stderr=subprocess.STDOUT)
                self.children.append(child)
                try:
                    if scenario=='matching-committed':
                        self.wait_ready(13384,child)
                        session=requests.Session();session.trust_env=False
                        response=session.post('http://127.0.0.1:13384/api/auth/login',json={'username':'testuser','password':self.password,'account_type':'user'},timeout=10)
                        self.check(response.status_code==200,'Expired original proof: packed client real TEST login works')
                        for module in ('xmp-creative','video-review'):
                            response=session.get('http://127.0.0.1:13384/api/tools/'+module+'/settings',timeout=10)
                            self.check(response.status_code==200 and 'TEST-team-vision-key' not in response.text and 'TEST-team-xmp-secret' not in response.text,'Shared config readable and masked after expiry '+module)
                    else:
                        child.wait(timeout=30);self.check(child.returncode!=0,'Expired '+scenario+' startup rejected before HTTP ready')
                finally:
                    if child.poll() is None:child.terminate();child.wait(timeout=15)
            self.check(self.snapshot_config()==before_config and self.get_inventory()==before_schema,'Receipt startup scenarios do not change config/schema')
            self.report['expiry_startup_ordinary_gate_passed']=True
            self.report['synthetic_approval_fixture_only']=True
        finally:
            for path in (proof_path,evidence_path,receipt_path,directory/'installed-release.json'):
                path.unlink(missing_ok=True)


    def test_35_real_extracted_pilot_commands_and_upgrade_precheck(self):
        """Actual shell/Python entry on TEST clone; GUI selection/approval are mocked."""
        import sys,os,shutil,subprocess,zipfile,py_compile
        from datetime import datetime,timedelta,timezone
        from ..common import sha256
        from .create_pilot_bundle import build
        from ..tests.test_updater import legacy
        target=legacy(self.work/'apps/colleague-fixture/EvaDance')
        shutil.copy2(self.roots['new']/'.env',target/'.env')
        (target/'.venv').symlink_to(base.SOURCE/'.venv',target_is_directory=True)
        materials=self.work/'TEST-command-materials'
        ep=materials/'.eva-updater/compatibility/evidence.json'
        evidence=dict(fixture='INTEGRATION TEST ONLY - simulated approval, not production signature',real_mysql=True,
                      acceptance_passed=True,production_schema_match=True,release_fingerprint=self.release.fingerprint,
                      schema_sha256=self.schema,production_schema_sha256=self.schema,evidence_files={})
        write_json(ep,evidence)
        now=datetime.now(timezone.utc)
        proof=dict(fixture='TEST ONLY',administrator='INTEGRATION TEST ONLY',administrator_confirmed=True,
                   isolated_test_passed=True,release_fingerprint=self.release.fingerprint,schema_sha256=self.schema,
                   evidence='.eva-updater/compatibility/evidence.json',evidence_sha256=sha256(ep),
                   issued_at=(now-timedelta(minutes=1)).isoformat(),expires_at=(now+timedelta(days=7)).isoformat())
        write_json(materials/'.eva-updater/db-validation.json',proof)
        write_json(materials/'release-contract.json',dict(manifest=self.release.manifest,release_fingerprint=self.release.fingerprint,archive_sha256=base.BUNDLE_SHA))
        ready=self.work/'TEST-command-readiness.json';write_json(ready,dict(pilot_authorized=True,backup_ready=True,maintenance_plan_prepared=True,fixture='TEST ONLY'))
        receipt=build(materials,base.BUNDLE,ready,self.work/'TEST-command-distribution',formal=True)
        extracted=self.work/'TEST-real-extraction';extracted.mkdir()
        with zipfile.ZipFile(receipt['path']) as z:z.extractall(extracted)
        packet=next(extracted.iterdir())
        stub=self.work/'command-stubs';stub.mkdir();osa=stub/'osascript'
        import shlex
        osa.write_text('#!/bin/bash\ncase "$*" in *"choose folder"*) printf "%s\\n" '+shlex.quote(str(target))+';; *) exit 1;; esac\n');osa.chmod(0o755)
        env={'PATH':str(stub)+':'+os.environ.get('PATH',''),'HOME':str(self.work/'TEST-command-home'),
             'LANG':'en_US.UTF-8','PYTHONDONTWRITEBYTECODE':'1','PYTHONIOENCODING':'utf-8'}
        Path(env['HOME']).mkdir()
        before={n:sha256(target/n) for n in ('.env','client.env','backend/main.py','data/tools/video-review/reports/old.xlsx')}
        def command(label,stdin='\n',expected=0):
            r=subprocess.run(['/bin/bash',str(packet/label),'--target',str(target)] if label!='「试点准备助手」.command' else ['/bin/bash',str(packet/label)],
                             input=stdin,text=True,encoding='utf-8',errors='replace',capture_output=True,cwd=packet,env=env,timeout=60)
            # Outputs contain only TEST credentials; logs remain within the private test work.
            (self.work/(label+'.private-test.log')).write_text(r.stdout+r.stderr)
            self.check(r.returncode==expected,'Actual '+label+' expected return '+str(expected))
            self.check('发布包含未登记文件或缺少文件' not in r.stdout+r.stderr,'No cache false positive '+label)
            return r
        write_json(target/'.eva-updater/db-validation.json',{'previous':'TEST ONLY earlier prepared proof'})
        write_json(target/'.eva-updater/compatibility/evidence.json',{'previous':'TEST ONLY earlier evidence'})
        old_proof=sha256(target/'.eva-updater/db-validation.json')
        command('「试点准备助手」.command','READY\n\n')
        self.check((target/'.eva-updater/db-validation.json').is_file(),'Actual helper installs formal-shape TEST proof at correct original root')
        histories=list((target/'.eva-updater/material-history').iterdir())
        self.check(len(histories)==1 and sha256(histories[0]/'db-validation.json')==old_proof,'Earlier failed-pilot materials retained intact')
        command('「试点准备助手」.command','READY\n\n')
        self.check(len(list((target/'.eva-updater/material-history').iterdir()))==1,'Repeated same-version helper is idempotent')
        for _ in range(3):command('「检查EVA版本」.command')
        modules=sorted(p for p in (self.release.root/'updater').glob('*.py'))[:9]
        caches=packet/'upgrade/updater/__pycache__';caches.mkdir(parents=True)
        for source in modules:py_compile.compile(str(source),cfile=str(caches/(source.stem+'.cpython-312.pyc')),doraise=True)
        command('「检查EVA版本」.command')
        r=command('「一键升级EVA」.command',expected=1)
        self.check('共享库任务也会保守阻止升级' in r.stdout+r.stderr,'Real running TEST sentinel still blocks upgrade')
        # Only this synthetic TEST sentinel is changed; real data is never used here.
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE vr_jobs SET status='failed' WHERE job_id='TEST-other-running' AND status='running'")
                self.check(cur.rowcount==1,'Temporarily settle known synthetic sentinel only')
        try:
            r=command('「一键升级EVA」.command',expected=1)
            self.check('旧程序存在本地修改' in r.stdout+r.stderr,'Actual pinned CLI passed real TEST MySQL upgrade precheck, then operator cancellation')
        finally:
            with self.db() as conn:
                with conn.cursor() as cur:cur.execute("UPDATE vr_jobs SET status='running' WHERE job_id='TEST-other-running' AND status='failed'")
        command('「恢复旧版本」.command',expected=1)
        self.check(all(sha256(target/n)==v for n,v in before.items()),'Cancel/failure keeps original protected data and code unchanged')
        self.check(not list(packet.glob('__pycache__/*')),'Four new launchers do not create package-local Python caches')
        self.report['real_extracted_shell_entries_passed']=True
        self.report['real_test_mysql_upgrade_precheck_passed']=True
        self.report['gui_dialogs_mocked']=True
        self.report['real_colleague_upgrade_executed']=False
        self.report['cache_generated_and_ignored_without_execution']=len(modules)


    def test_36_git_independent_files_and_actual_mysql_new_root_gate(self):
        """Real Git/files/MySQL; dependency installation and process health mocked."""
        import subprocess,shutil,sys
        from datetime import datetime,timedelta,timezone
        from .. import git_migration as gm
        from ..engine import Engine
        from ..tests.test_updater import legacy,MockEngine
        from ..tests.test_git_migration import FS
        from ..common import sha256,object_hash
        home=self.work/'TEST-GIT-home';(home/'Desktop').mkdir(parents=True)
        source=legacy(home/'Desktop/EvaDance');shutil.copy2(self.roots['new']/'.env',source/'.env')
        file=source/'backend/plugins/tools_video_review/service.py';file.parent.mkdir(parents=True);file.write_text('# TEST old behavior\n')
        for args in (('init',),('config','user.email','test@example.invalid'),('config','user.name','TEST'),('add','.'),('commit','-m','TEST only original')):
            subprocess.run(['git','-C',str(source),*args],check=True,capture_output=True)
        file.write_text('# TEST local custom behavior for review\n')
        before=gm.files_digest(source)
        materials=self.work/'TEST-GIT-materials';ep=materials/'.eva-updater/compatibility/evidence.json'
        evidence=dict(fixture='TEST ONLY synthetic approval',real_mysql=True,acceptance_passed=True,production_schema_match=True,release_fingerprint=self.release.fingerprint,schema_sha256=self.schema,production_schema_sha256=self.schema,evidence_files={})
        write_json(ep,evidence);now=datetime.now(timezone.utc)
        proof=dict(fixture='TEST ONLY',administrator='TEST ONLY',administrator_confirmed=True,isolated_test_passed=True,release_fingerprint=self.release.fingerprint,schema_sha256=self.schema,evidence='.eva-updater/compatibility/evidence.json',evidence_sha256=sha256(ep),issued_at=(now-timedelta(minutes=1)).isoformat(),expires_at=(now+timedelta(days=7)).isoformat())
        write_json(materials/'.eva-updater/db-validation.json',proof);write_json(materials/'release-contract.json',dict(manifest=self.release.manifest,release_fingerprint=self.release.fingerprint,archive_sha256=base.BUNDLE_SHA))
        ready=self.work/'TEST-GIT-ready.json';write_json(ready,dict(fixture='TEST ONLY',pilot_authorized=True,backup_ready=True,maintenance_plan_prepared=True))
        from ..pilot_materials import install
        class RealGateMock(MockEngine):
            database=Engine.database
            def __init__(self,release,root,services=None):
                super().__init__(release,root,services)
                if root.resolve()!=source.resolve() and not (root/'.venv').exists():
                    (root/'.venv').symlink_to(base.SOURCE/'.venv',target_is_directory=True) # TEST destination dependency fixture only.
        with patch('pathlib.Path.home',return_value=home),patch.object(gm,'source_autostart'),patch.object(gm,'Engine',RealGateMock),patch.object(gm,'MigrationServices',FS):
            m=gm.Migration(self.release,source)
            install(materials,source,ready,confirmed=True,maintenance_confirmed=True)
            with self.assertRaises(UpdateError):m.run(confirmed=True)
            self.check(not m.destination.exists(),'Unreviewed actual Git blocks before destination creation')
            p=m.plan();write_json(m.control/'review-approved.json',dict(fixture='TEST ONLY',administrator='TEST ONLY',administrator_confirmed=True,source=p['source'],source_code_fingerprint=p['source_code_fingerprint'],release_fingerprint=p['release_fingerprint'],files={n:dict(v,decision='use_release',reason='TEST custom comment behavior reviewed') for n,v in p['local_code'].items()}))
            # Existing synthetic global running job still blocks real migration preflight.
            try:m.run(confirmed=True)
            except UpdateError as e:self.check('共享库任务' in str(e),'Actual MySQL running job blocks Git migration')
            else:raise UpdateError('Real running sentinel must block')
            shutil.rmtree(m.destination) # TEST-only failed fixture with no service switch; production never removes a directory.
            with self.db() as conn:
                with conn.cursor() as c:c.execute("UPDATE vr_jobs SET status='failed' WHERE job_id='TEST-other-running' AND status='running'")
            try:
                result=m.run(confirmed=True);self.check(result['status']=='success','Independent file migration with real TEST MySQL gate')
                self.check(not (m.destination/'.git').exists(),'New client not Git')
                self.check(sha256(m.destination/'.eva-updater/db-validation.json')==sha256(materials/'.eva-updater/db-validation.json'),'New root validates exact current proof')
                receipt=read_json(m.destination/'.eva-updater/compatibility-receipt.json');self.check(receipt['root']==str(m.destination.resolve()),'Fresh success receipt binds new installation path')
            finally:
                with self.db() as conn:
                    with conn.cursor() as c:c.execute("UPDATE vr_jobs SET status='running' WHERE job_id='TEST-other-running' AND status='failed'")
            self.check(gm.files_digest(source)==before,'Whole original Git/index/worktree and local data unchanged')
        self.report['git_migration_real_mysql_gate_passed']=True
        self.report['git_migration_services_dependencies_mocked']=True
        self.report['real_colleague_upgrade_executed']=False

# Retest only functions touching changed auth collation, config defaults/order,
# vr_jobs order/owner index, XMP order and da_sources/BI constraints. Unit/plugin
# results and untouched input/path/installation scenarios remain prior evidence.
SELECTED = (1,2,3,4,5,6,7,8,9,12,13,14,15,16,17,18,20,24,25,26,27,29,30,31)


def main():
    global METADATA,MYSQLD,PRODUCTION_SNAPSHOT
    p=argparse.ArgumentParser();p.add_argument('--metadata',type=Path,required=True);p.add_argument('--work',type=Path,required=True)
    p.add_argument('--bundle',type=Path,required=True);p.add_argument('--sha256',required=True);p.add_argument('--authorized-extra-instance',action='store_true')
    p.add_argument('--mysqld',type=Path,default=MYSQLD)
    p.add_argument('--production-snapshot',type=Path);p.add_argument('--select',help='Explicit comma-separated test numbers for supplemental runs');a=p.parse_args()
    METADATA=a.metadata.resolve();MYSQLD=a.mysqld.resolve();base.WORK=a.work;base.AUTHORIZED=a.authorized_extra_instance;base.BUNDLE=a.bundle;base.BUNDLE_SHA=a.sha256
    PRODUCTION_SNAPSHOT=a.production_snapshot.resolve() if a.production_snapshot else None
    selected=tuple(int(n) for n in a.select.split(',')) if a.select else SELECTED
    names=[n for n in unittest.defaultTestLoader.getTestCaseNames(ProductionStructureIntegration) if int(n.split('_')[1]) in selected]
    if not names:raise UpdateError('No applicable targeted tests selected')
    result=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(ProductionStructureIntegration(n) for n in names))
    output=a.work/'real-integration.json'
    if output.exists():
        report=read_json(output);failed={test._testMethodName for test,_ in result.failures+result.errors if hasattr(test,'_testMethodName')}
        report.update(tests_run=result.testsRun,passed=result.testsRun-len(result.failures)-len(result.errors),failures=len(result.failures),errors=len(result.errors),
                      isolated_acceptance_passed=result.wasSuccessful(), acceptance_passed=result.wasSuccessful())
        for check in report['checks']:check['passed']=check['test'] not in failed
        write_json(output,report,0o644)
    return 0 if result.wasSuccessful() else 1


if __name__=='__main__':raise SystemExit(main())
