"""Opt-in real MySQL + old/new HTTP integration. Providers are localhost protocol stubs.

No production settings are loaded. This report never signs a production attestation.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import io
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..build_release import source_files
from ..common import UpdateError, read_json, write_json, sha256
from ..database import schema_digest, validate_database, inspect_database
from ..release import prepare_update
from .audit import catalog, permission_constants
from .fixtures import prepare_schema
from .isolated_mysql import IsolatedMySQL
from .mysql_probe import inspect

SOURCE = Path(__file__).resolve().parents[3]
LEGACY = Path('/Users/apple/Desktop/电脑文件备份/视频审核插件/EvaDance')
WORK = None
AUTHORIZED = False
BUNDLE = None
BUNDLE_SHA = None


class ProviderStub:
    def __init__(self):
        self.calls = []; self.server = None
        outer = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def reply(self, data):
                raw = json.dumps(data, ensure_ascii=False).encode()
                self.send_response(200); self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)
            def do_GET(self):
                if self.path == '/tiny.mp4' and getattr(outer,'video_path',None):
                    data=outer.video_path.read_bytes();start=0;end=len(data)-1
                    raw_range=self.headers.get('Range','')
                    if raw_range.startswith('bytes='):
                        left,right=raw_range[6:].split('-',1);start=int(left or 0);end=min(int(right or end),end)
                    self.send_response(206 if raw_range else 200);self.send_header('Content-Type','video/mp4')
                    self.send_header('Accept-Ranges','bytes');self.send_header('Content-Length',str(end-start+1))
                    if raw_range:self.send_header('Content-Range',f'bytes {start}-{end}/{len(data)}')
                    self.end_headers();self.wfile.write(data[start:end+1]);return
                self.reply({'data': [{'id': 'TEST-vision-model'}]})
            def do_HEAD(self):
                if self.path == '/tiny.mp4' and getattr(outer,'video_path',None):
                    self.send_response(200);self.send_header('Content-Type','video/mp4')
                    self.send_header('Content-Length',str(outer.video_path.stat().st_size));self.end_headers()
                else:self.send_response(404);self.end_headers()
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
                if self.path.endswith('chat/completions'):
                    outer.calls.append({'kind': 'vision', 'authenticated': self.headers.get('Authorization') == 'Bearer TEST-team-vision-key',
                                        'model_correct': body.get('model') == 'TEST-vision-model'})
                    result = {'pip': False, 'corner': '无', 'langs': [], 'reason': '本地模拟结果', 'has_issue': False,
                              'blooper': False, 'is_continuous': True, 'violation': False}
                    self.reply({'choices': [{'message': {'content': json.dumps(result, ensure_ascii=False)}}]}); return
                sign = hashlib.md5(('TEST-team-xmp-secret' + str(body.get('timestamp'))).encode()).hexdigest()
                outer.calls.append({'kind': 'xmp', 'authenticated': body.get('sign') == sign,
                                    'client_id_correct': body.get('client_id') == 'TEST-team-xmp-id'})
                if self.path.endswith('folder/list'):
                    data = [{'folder_id': 42, 'folder_name': 'TEST企业素材库', 'folder_type': 2}]
                elif self.path.endswith('material/list'):
                    data = [{'material_id': 101, 'user_material_id': 101, 'material_name': '测试素材原名',
                             'file_url': outer.base + '/tiny.mp4', 'folder_id': 42, 'folder_name': 'TEST企业素材库',
                             'format': 'mp4', 'material_type': 1, 'duration': 2, 'size': 2048,
                             'md5_file_id': 'test-md5', 'created_time': '2026-10-12 10:00:00', 'is_deleted': 0}]
                else: data = [{'tag_name': 'TEST'}]
                self.reply({'code': 0, 'data': data})
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True); self.thread.start()
    def stop(self): self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=3)


class RealDatabaseIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not AUTHORIZED: raise UpdateError('真实集成测试必须明确授权独立实例')
        cls.work = WORK.resolve(); cls.children = []; cls.stub = None; cls.instance = None
        cls.report = {'real_mysql': False, 'production_schema_match': False, 'production_schema_sha256': None,
                      'administrator_confirmed': False, 'scope': 'isolated MySQL/source compatibility',
                      'providers': 'localhost XMP and vision HTTP stubs; no paid API', 'checks': []}
        cls.addClassCleanup(cls.cleanup)
        cls.release = None
        if BUNDLE:
            cls.release = prepare_update(BUNDLE, expected_sha256=BUNDLE_SHA)
            cls.report['release_fingerprint'] = cls.release.fingerprint
            cls.report['archive_sha256'] = sha256(BUNDLE)
        cls.target_source = cls.release.package if cls.release else SOURCE
        for port in (13306, 13380, 13381, 13382, 13383, 13384):
            with socket.socket() as probe: probe.bind(('127.0.0.1', port))
        if cls.work.exists(): raise UpdateError('拒绝复用已有验收目录')
        cls.instance = IsolatedMySQL(cls.work, Path('/opt/homebrew/opt/mysql@8.4/bin/mysqld'))
        cls.instance.start(authorized=True); cls.report['instance'] = cls.instance.identity; cls.report['real_mysql'] = True
        cls.stub = ProviderStub()
        for database, root in [('eva_acceptance_legacy', LEGACY), ('eva_acceptance_target', cls.target_source)]:
            ddl = prepare_schema(root, cls.work / (database + '-create.sql'))
            with cls.instance.connect() as conn:
                with conn.cursor() as cur: cur.execute(f'CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci')
            with cls.instance.connect(database) as conn:
                with conn.cursor() as cur:
                    for statement in ddl: cur.execute(statement)
                inventory = inspect(conn)
                write_json(cls.work / (database + '-inventory.json'), inventory, 0o644)
            cls.report[database] = {'tables': len(inventory['tables']), 'schema_sha256': schema_digest(inventory)}
        cls.schema = cls.report['eva_acceptance_target']['schema_sha256']
        cls.roots = {}
        names, _ = source_files(SOURCE)
        for kind, source in [('new', cls.target_source), ('old', LEGACY)]:
            root = cls.work / 'apps' / kind; root.mkdir(parents=True)
            selected = cls.release.manifest['files'] if kind == 'new' and cls.release else names
            for name in selected:
                src = source / name
                if src.is_file() and not src.is_symlink():
                    dest = root / name; dest.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(src, dest)
            if kind == 'new' and cls.release is None: write_json(root / 'version.json', {'version': 'TEST-source', 'build_id': 'TEST-config-integration'}, 0o644)
            root.joinpath('.eva-updater').mkdir(exist_ok=True)
            cls.roots[kind] = root
            cfg = cls.instance.client_credentials
            lines = [f'MYSQL_{key.upper()}={cfg[key]}' for key in ('host', 'port', 'user', 'password', 'database')]
            lines += ['EVA_ENV=development', 'EVA_LOCAL_DEV_AUTH=0', 'EVA_ADMIN_RESET_PASSWORD=0',
                      'VIDEO_REVIEW_LOCK_MODEL=0', 'VIDEO_REVIEW_MAX_CONCURRENT=2', 'XMP_CLIENT_ID=',
                      'XMP_CLIENT_SECRET=', 'VIDEO_REVIEW_API_KEY=', 'TEST_ENVIRONMENT=TEST',
                      'DRAMA_DISABLE_LEGACY_BOOTSTRAP=1']
            (root / '.env').write_text('\n'.join(lines) + '\n'); (root / '.env').chmod(0o600)
            write_json(root / 'config.yaml', {})
        cls.password = secrets.token_urlsafe(18) + '!'
        cls.seed()
        cls.before_auth = cls.snapshot_auth()
        cls.before_config = cls.snapshot_config()
        cls.before_schema = cls.get_inventory()
        for kind, port in [('old', 13382), ('new', 13380)]:
            root = cls.roots[kind]
            command = [sys.executable, str(SOURCE/'tools/eva_updater/acceptance/runtime_harness.py'), '--work', str(cls.work),
                       '--root', str(root), '--port', str(port), '--schema-sha256', cls.schema]
            env = {'PATH': os.environ.get('PATH', ''), 'HOME': os.environ.get('HOME', ''), 'LANG': 'en_US.UTF-8',
                   'XDG_CACHE_HOME': str(cls.work/'cache'),
                   'PYTHONPATH': str(SOURCE), 'PYTHONDONTWRITEBYTECODE': '1'}
            log = cls.work / (kind + '-private-runtime.log')
            with log.open('w') as stream:
                log.chmod(0o600); child = subprocess.Popen(command, cwd=root, env=env, stdout=stream, stderr=subprocess.STDOUT)
            cls.children.append(child)
            cls.wait_ready(port, child)
        cls.auth_unchanged_at_start = cls.snapshot_auth() == cls.before_auth
        cls.config_unchanged_at_start = cls.snapshot_config() == cls.before_config
        cls.schema_unchanged_at_start = cls.get_inventory() == cls.before_schema
        import requests
        cls.sessions = {}
        for key, port, username, role in [('admin', 13380, 'testadmin', 'admin'), ('user', 13380, 'testuser', 'user'),
                                          ('other', 13380, 'testother', 'user'), ('olduser', 13382, 'testuser', 'user'),
                                          ('oldadmin', 13382, 'testadmin', 'admin')]:
            session = requests.Session(); session.trust_env = False
            response = session.post(f'http://127.0.0.1:{port}/api/auth/login',
                                    json={'username': username, 'password': cls.password, 'account_type': role}, timeout=10)
            if response.status_code != 200: raise UpdateError('测试账号登录失败：' + key + ' HTTP ' + str(response.status_code))
            cls.sessions[key] = session
        cls.create_video()
        cls.start_frontends()

    @classmethod
    def db(cls): return cls.instance.connect('eva_acceptance_target')

    @classmethod
    def get_inventory(cls):
        with cls.db() as conn: return inspect(conn)

    @classmethod
    def snapshot_auth(cls):
        result = {}
        with cls.db() as conn:
            with conn.cursor() as cur:
                for table in ('users', 'roles', 'permissions', 'role_permissions', 'user_roles', 'user_permission_overrides'):
                    cur.execute('SELECT * FROM `' + table + '`'); result[table] = sorted([repr(r) for r in cur.fetchall()])
        return result

    @classmethod
    def snapshot_config(cls):
        with cls.db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT * FROM vr_settings'); vr = cur.fetchall()
                cur.execute('SELECT * FROM xc_settings'); xc = cur.fetchall()
        return {'vr': repr(vr), 'xc': repr(xc)}

    @classmethod
    def seed(cls):
        from pwdlib import PasswordHash
        password_hash = PasswordHash.recommended().hash(cls.password)
        with cls.db() as conn:
            with conn.cursor() as cur:
                tables = catalog(cls.target_source)['tables']
                for name, record in tables.items():
                    if name.endswith('_settings') and 'id' in record['columns']:
                        cur.execute(f'INSERT INTO `{name}` (id) VALUES (1)')
                # Existing startup validates these public service roots even when scheduled jobs are disabled.
                # No Satori credentials are seeded and the network sandbox rejects that external host.
                for table in ('td_settings','da_settings','as_settings','na_settings'):
                    cur.execute(f'UPDATE `{table}` SET satori_base_url=%s WHERE id=1', ('https://satori-bi.shortswave.com',))
                cur.execute("UPDATE vr_settings SET api_key=%s,api_base_url=%s,model_name=%s,ffmpeg_dir=%s WHERE id=1",
                            ('TEST-team-vision-key', cls.stub.base + '/v1', 'TEST-vision-model', '/Users/TEST-admin-only/ffmpeg'))
                cur.execute("UPDATE xc_settings SET client_id=%s,client_secret=%s,api_base=%s,folder_type=2,schedule_enabled=0 WHERE id=1",
                            ('TEST-team-xmp-id', 'TEST-team-xmp-secret', cls.stub.base))
                for uid, username in [(1, 'testadmin'), (2, 'testuser'), (3, 'testother')]:
                    cur.execute('INSERT INTO users(id,username,password_hash,employee_no,real_name,display_name,email,status,access_level) VALUES(%s,%s,%s,%s,%s,%s,%s,1,2)',
                                (uid, username, password_hash, 'TEST-'+str(uid), username, username, username+'@invalid.test'))
                for rid, code in [(1, 'admin'), (2, 'user')]:
                    cur.execute('INSERT INTO roles(id,code,name,description) VALUES(%s,%s,%s,%s)', (rid, code, code, 'TEST only'))
                codes = set(permission_constants(cls.target_source)) | set(permission_constants(LEGACY))
                for pid, code in enumerate(sorted(codes), 1):
                    cur.execute('INSERT INTO permissions(id,code,name,category) VALUES(%s,%s,%s,%s)', (pid, code, code, 'TEST'))
                    if code in {'admin.users', 'drama.rule.manage'}:
                        cur.execute('INSERT INTO role_permissions(role_id,permission_id) VALUES(1,%s)', (pid,))
                    elif not code.startswith(('eva.account.', 'admin.', 'drama.rule.', 'drama.user.')):
                        cur.execute('INSERT INTO role_permissions(role_id,permission_id) VALUES(2,%s)', (pid,))
                        # The historical client reads direct user grants, not ordinary role grants.
                        for uid in (2,3):
                            cur.execute("INSERT INTO user_permission_overrides(user_id,permission_id,effect,granted_by) VALUES(%s,%s,'allow',1)", (uid,pid))
                for uid, role in [(1, 1), (2, 2), (3, 2)]: cur.execute('INSERT INTO user_roles(user_id,role_id) VALUES(%s,%s)', (uid, role))
                for number, kind in [(116, 'optimizer'), (117, 'spend'), (135, 'spend')]:
                    cur.execute('INSERT INTO da_sources(code,name,dashboard_url,fact_table,schema_kind,enabled) VALUES(%s,%s,%s,%s,%s,0)',
                                ('satori_dash_'+str(number), 'TEST source', 'http://invalid.test/dashboard_group/11/'+str(number), 'bi_satori_dash_'+str(number), kind))
                cur.execute("INSERT INTO ap_push_rules(code,name,source_code,enabled,recipients_json) VALUES('daily_drama_summary','TEST','satori_dash_135',0,'[]')")
                report = cls.work / 'historical-report.xlsx'
                from openpyxl import Workbook
                wb = Workbook(); wb.active.append(['文件名', '总体判定', '备注/错误']); wb.active.append(['历史素材原名.mp4', '通过', 'TEST']); wb.save(report)
                cur.execute('INSERT INTO vr_jobs(job_id,status,video_count,report_paths_json,owner_user_id,created_at) VALUES(%s,%s,1,%s,2,NOW())',
                            ('TEST-history', 'success', json.dumps([str(report)], ensure_ascii=False)))
                cur.execute("INSERT INTO vr_jobs(job_id,status,owner_user_id,created_at) VALUES('TEST-other-running','running',3,NOW())")
                cur.execute("INSERT INTO xc_jobs(job_id,status,item_count,created_at) VALUES('TEST-old-xmp-history','done',0,NOW())")
                cur.execute("INSERT INTO pf_documents(doc_key,payload) VALUES('TEST-config','{}')")

    @classmethod
    def wait_ready(cls, port, child):
        import requests
        end = time.monotonic() + 45
        while time.monotonic() < end:
            if child.poll() is not None: raise UpdateError('隔离应用退出：端口 ' + str(port))
            try:
                response = requests.get(f'http://127.0.0.1:{port}/api/health/ready', timeout=2)
                data = response.json()
                if data.get('initialization_failures'): raise UpdateError('初始化失败：' + ','.join(data['initialization_failures']))
                if response.status_code == 200 and data.get('ready'): return
            except (requests.RequestException, ValueError): pass
            time.sleep(.2)
        raise UpdateError('隔离应用 ready 超时')

    @classmethod
    def create_video(cls):
        cls.video = cls.work / '测试原名.mp4'
        result = subprocess.run([shutil.which('ffmpeg'), '-y', '-f', 'lavfi', '-i', 'color=c=black:s=160x120:r=10',
                                 '-t', '2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(cls.video)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        if result.returncode: raise UpdateError('测试小视频生成失败')
        cls.stub.video_path=cls.video

    @classmethod
    def start_frontends(cls):
        import requests
        for kind, front, back in [('new', 13381, 13380), ('old', 13383, 13382)]:
            path = cls.roots[kind] / 'frontend'
            path.joinpath('node_modules').symlink_to(SOURCE / 'frontend/node_modules', target_is_directory=True)
            path.joinpath('vite.config.ts').write_text("import { defineConfig } from 'vite';import react from '@vitejs/plugin-react';\n"
                  + f"export default defineConfig({{plugins:[react()],cacheDir:'./.test-vite',server:{{host:'127.0.0.1',port:{front},strictPort:true,proxy:{{'/api':{{target:'http://127.0.0.1:{back}'}}}}}}}});\n")
            log = cls.work / (kind + '-private-frontend.log')
            with log.open('w') as stream:
                log.chmod(0o600)
                env = {'PATH':os.environ.get('PATH',''), 'HOME':os.environ.get('HOME',''), 'LANG':'en_US.UTF-8',
                       'npm_config_cache':str(cls.work/'npm-cache')}
                child = subprocess.Popen([shutil.which('npm'), 'run', 'dev', '--', '--host', '127.0.0.1'], cwd=path, env=env, stdout=stream, stderr=subprocess.STDOUT)
            cls.children.append(child)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if child.poll() is not None: raise UpdateError('测试前端退出')
                try:
                    response = requests.get(f'http://127.0.0.1:{front}/', timeout=1)
                    if response.status_code == 200: break
                except requests.RequestException: pass
                time.sleep(.2)
            else: raise UpdateError('测试前端超时')

    def setUp(self): self.started = time.monotonic()
    def tearDown(self):
        self.report['checks'].append({'test': self._testMethodName, 'seconds': round(time.monotonic()-self.started, 3)})

    def check(self, condition, name):
        if not condition: raise AssertionError(name)

    def api(self, key, path, method='GET', body=None):
        port = 13382 if key.startswith('old') else 13380
        return self.sessions[key].request(method, f'http://127.0.0.1:{port}' + path, json=body, timeout=15)

    def test_01_real_mysql_identity_and_schema(self):
        self.check(self.instance.identity['version'].startswith('8.4.11'), 'server version')
        self.check(self.report['eva_acceptance_legacy']['tables'] == 47, 'old structure')
        self.check(self.report['eva_acceptance_target']['tables'] == 50, 'new structure')
        self.check(schema_digest(self.get_inventory()) == self.schema, 'fingerprint stable')
        if self.release:
            data=self.api('user','/api/health/ready').json()
            self.check(data.get('build_id')==self.release.manifest['build_id'],'actual candidate build identity')

    def test_02_startup_keeps_auth_config_and_schema(self):
        self.check(self.auth_unchanged_at_start, 'auth changed at startup')
        self.check(self.config_unchanged_at_start, 'settings changed at startup')
        self.check(self.schema_unchanged_at_start, 'schema changed at startup')

    def test_03_old_new_login_sessions_and_permissions(self):
        for key in self.sessions:
            response = self.api(key, '/api/auth/me'); self.check(response.status_code == 200, key+' session')
        self.check(self.api('user', '/api/auth/users').status_code == 403, 'non-admin account management')
        self.check(self.api('admin', '/api/auth/users').status_code == 200, 'admin account management')
        self.check('eva.account.manage' in self.api('admin','/api/auth/me').json()['user']['permissions'],'legacy admin management read alias')
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM role_permissions rp JOIN roles r ON r.id=rp.role_id JOIN permissions p ON p.id=rp.permission_id WHERE r.code='admin' AND p.code='eva.account.manage'")
                self.check(cur.fetchone()[0]==0,'legacy alias does not rewrite database grants')

    def test_04_failed_login(self):
        response = self.api('user', '/api/auth/login', 'POST', {'username': 'testuser', 'password': 'wrong TEST password', 'account_type': 'user'})
        self.check(response.status_code == 401, 'bad password')

    def test_05_shared_xmp_without_env_and_masking(self):
        data = self.api('user', '/api/tools/xmp-creative/settings').json()
        self.check(data.get('api_ready') and data.get('has_client_secret'), 'shared XMP readiness')
        self.check(data.get('client_id') == 'TEST-team-xmp-id' and data.get('api_base') == self.stub.base, 'XMP source')
        self.check('client_secret' not in data and not data.get('can_edit_shared'), 'XMP masking and read only')
        self.check(data.get('folder_type') == 2 and data.get('schedule_enabled') is False, 'company library/schedule')

    def test_06_shared_video_without_env_and_masking(self):
        for key in ('user', 'olduser'):
            data = self.api(key, '/api/tools/video-review/settings').json()
            self.check(data.get('has_api_key') and data.get('model_name') == 'TEST-vision-model', 'video effective config')
            self.check('api_key' not in data and data.get('api_base_url') == self.stub.base+'/v1', 'video masking/base')

    def test_07_unauthorized_global_config_writes(self):
        before = self.snapshot_config()
        for key, path, body in [('user', '/api/tools/xmp-creative/settings', {'client_secret': 'TEST-attack'}),
                                ('user', '/api/tools/video-review/settings', {'api_key': 'TEST-attack'}),
                                ('olduser', '/api/tools/video-review/settings', {'api_key': 'TEST-attack'})]:
            self.check(self.api(key, path, 'PATCH', body).status_code == 403, 'config permission '+key+path)
        self.check(self.snapshot_config() == before, 'unauthorized config mutation')

    def test_08_admin_without_business_permission_can_save(self):
        for path in ('/api/tools/xmp-creative/settings', '/api/tools/video-review/settings'):
            self.check(self.api('admin', path).json().get('can_edit_shared') is True, 'admin settings capability')
            self.check(self.api('admin', path, 'PATCH', {}).status_code == 200, 'admin save')
        before=self.snapshot_config()
        self.check(self.api('admin','/api/tools/xmp-creative/settings/test','POST',{}).status_code==200,'admin XMP connection test')
        self.check(self.snapshot_config()==before,'test connection must not save configuration')

    def test_09_blank_and_masked_secrets_preserved(self):
        for value in ('', '********', '********cret', None):
            for path, column in [('/api/tools/xmp-creative/settings', 'client_secret'), ('/api/tools/video-review/settings', 'api_key')]:
                self.check(self.api('admin', path, 'PATCH', {column: value}).status_code == 200, 'secret placeholder save')
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT client_secret FROM xc_settings WHERE id=1'); self.check(cur.fetchone()[0] == 'TEST-team-xmp-secret', 'XMP secret preserved')
                cur.execute('SELECT api_key FROM vr_settings WHERE id=1'); self.check(cur.fetchone()[0] == 'TEST-team-vision-key', 'VR key preserved')

    def test_10_models_override_cannot_exfiltrate_team_key(self):
        before = len(self.stub.calls)
        self.check(self.api('user', '/api/tools/video-review/settings/models', 'POST', {'api_base_url': self.stub.base+'/attack'}).status_code == 403, 'model endpoint authorization')
        self.check(len(self.stub.calls) == before, 'unauthorized model request')

    def test_11_missing_config_hints_and_default_base(self):
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE xc_settings SET client_id='',client_secret='',api_base='' WHERE id=1")
                cur.execute("UPDATE vr_settings SET api_key='' WHERE id=1")
        try:
            data = self.api('user', '/api/tools/xmp-creative/settings').json()
            self.check(data.get('api_ready') is False and len(data.get('missing_config', [])) == 2, 'missing XMP hints')
            self.check(data.get('api_base') == 'https://xmp-open.mobvista.com', 'XMP default base')
            data = self.api('user', '/api/tools/video-review/settings').json()
            self.check(data.get('has_api_key') is False and data.get('missing_config'), 'missing VR hint')
            response = self.api('user', '/api/tools/video-review/start', 'POST', {'inputs': [str(self.video)]})
            self.check(response.status_code == 400, 'missing VR key cannot start')
        finally:
            with self.db() as conn:
                with conn.cursor() as cur:
                    cur.execute('UPDATE xc_settings SET client_id=%s,client_secret=%s,api_base=%s WHERE id=1', ('TEST-team-xmp-id','TEST-team-xmp-secret',self.stub.base))
                    cur.execute('UPDATE vr_settings SET api_key=%s WHERE id=1', ('TEST-team-vision-key',))

    def test_12_xmp_sync_folders_material_names_and_csv(self):
        response = self.api('user', '/api/tools/xmp-creative/crawl', 'POST', {'folder_ids': [42]})
        self.check(response.status_code == 200, 'XMP create'); job = response.json()['job_id']
        end = time.monotonic()+25
        while time.monotonic()<end:
            data = self.api('user', '/api/tools/xmp-creative/jobs/'+job).json()
            if data.get('status') in ('done', 'error'): break
            time.sleep(.2)
        self.check(data.get('status') == 'done', 'XMP sync terminal state')
        items = data.get('items', []); self.check(len(items) == 1, 'XMP item count')
        self.check(items[0]['name'] == '测试素材原名' and items[0]['folder_id'] == 42, 'name/folder mapping')
        self.check(items[0]['video_url'] == self.stub.base+'/tiny.mp4', 'material URL')
        folders = self.api('user', '/api/tools/xmp-creative/folders?query=42&include_api=true').json()
        self.check(bool(folders.get('items')), 'folder API/cache')
        files = list((self.roots['new'] / 'data/tools/xmp-creative').rglob('*.csv'))
        self.check(bool(files), 'CSV artifact')
        with files[-1].open(encoding='utf-8-sig') as stream: rows = list(csv.DictReader(stream))
        self.check(bool(rows) and '测试素材原名' in repr(rows), 'CSV fields')
        self.check(any(call['authenticated'] for call in self.stub.calls if call['kind']=='xmp'), 'shared XMP credential actually used')

    def test_13_history_preview_download_and_user_isolation(self):
        for key in ('user', 'olduser'):
            self.check(self.api(key, '/api/tools/video-review/jobs/TEST-history').status_code == 200, 'old history readable')
            preview = self.api(key, '/api/tools/video-review/jobs/TEST-history/report/preview')
            self.check(preview.status_code == 200 and '历史素材原名' in preview.text, 'history preview')
            report = self.api(key, '/api/tools/video-review/jobs/TEST-history/report')
            self.check(report.status_code == 200 and report.content == (self.work/'historical-report.xlsx').read_bytes(), 'Excel bytes')
        for suffix in ('', '/report/preview', '/report'):
            self.check(self.api('other', '/api/tools/video-review/jobs/TEST-history'+suffix).status_code == 403, 'resource isolation')

    def test_14_real_video_runner_local_model_and_cross_version_tasks(self):
        bodies = []
        for key,remote in [('olduser',False),('user',False),('user',False),('user',True)]:
            body = {'inputs': [str(self.video)], 'mode': 'turbo', 'workers': 1, 'frame_workers': 1,
                    'blooper': False, 'cncheck': False, 'stylecheck': False, 'contcheck': False, 'violcheck': False}
            expected_name='测试原名'
            if remote:
                body['inputs']=[];body['urls']=[self.stub.base+'/tiny.mp4']
                body['url_names']={self.stub.base+'/tiny.mp4':'XMP素材原名.mp4'};expected_name='XMP素材原名'
            response = self.api(key, '/api/tools/video-review/start', 'POST', body)
            self.check(response.status_code == 200, 'video submit '+key); job = response.json()['job_id']; bodies.append(job)
            end = time.monotonic()+70
            while time.monotonic()<end:
                result = self.api(key, '/api/tools/video-review/jobs/'+job).json()
                if result.get('status') in ('success', 'failed', 'cancelled'): break
                time.sleep(.3)
            self.check(result.get('status') == 'success', 'video task terminal state '+key)
            for reader in ('olduser', 'user'):
                self.check(self.api(reader, '/api/tools/video-review/jobs/'+job).status_code == 200, 'cross version record')
                preview = self.api(reader, '/api/tools/video-review/jobs/'+job+'/report/preview')
                self.check(preview.status_code == 200 and expected_name in preview.text, 'runner preview original name')
                report = self.api(reader, '/api/tools/video-review/jobs/'+job+'/report')
                self.check(report.status_code == 200 and report.content.startswith(b'PK'), 'runner Excel download')
        calls = [row for row in self.stub.calls if row['kind']=='vision']
        self.check(bool(calls) and all(row['authenticated'] and row['model_correct'] for row in calls), 'shared vision key/model actually used')
        self.report['real_video_batches'] = len(bodies)

    def test_15_local_ffmpeg_does_not_change_shared_path(self):
        data = self.api('user', '/api/tools/video-review/settings').json()
        self.check(data.get('ffmpeg_available') and not data['ffmpeg_resolved'].startswith('/Users/TEST-admin-only'), 'local ffmpeg resolution')
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT ffmpeg_dir FROM vr_settings WHERE id=1')
                self.check(cur.fetchone()[0] == '/Users/TEST-admin-only/ffmpeg', 'shared ffmpeg path unchanged')

    def test_16_concurrent_record_not_reaped_by_other_client(self):
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM vr_jobs WHERE job_id='TEST-other-running'")
                self.check(cur.fetchone()[0] == 'running', 'shared running job changed')

    def test_17_old_new_configuration_consistency(self):
        old = self.api('olduser', '/api/tools/video-review/settings').json(); new = self.api('user', '/api/tools/video-review/settings').json()
        for field in ('api_base_url', 'model_name', 'api_key_masked', 'default_mode', 'default_blooper'):
            self.check(old.get(field) == new.get(field), 'shared setting '+field)

    def test_18_module_queries_and_frontends(self):
        import requests
        for port in (13381, 13383):
            self.check(requests.get(f'http://127.0.0.1:{port}/',timeout=5).status_code == 200,'frontend')
            self.check(requests.get(f'http://127.0.0.1:{port}/api/health/ready',timeout=5).json().get('ready'),'frontend API proxy')
        self.check(self.api('user', '/api/tools/data-analysis/sources').status_code == 200, 'data analysis sources')

    def test_19_server_privilege_and_guard_defense(self):
        import pymysql
        with pymysql.connect(**self.instance.client_credentials) as conn:
            with conn.cursor() as cur:
                try: cur.execute('CREATE TABLE unauthorized_TEST_only(id INT)')
                except pymysql.MySQLError as exc: self.check(exc.args[0] in (1142,1044), 'DDL denied by MySQL')
                else: self.fail('client unexpectedly created a table')

    def test_20_no_production_attestation_and_readonly_probe(self):
        inventory = inspect_database(self.roots['new'], sys.executable)
        self.check(inventory['schema_sha256'] == self.schema, 'V1 readonly fingerprint same')
        self.check('vr_jobs' in inventory['active_tables'], 'global task preflight')
        self.check(not (self.roots['new']/'.eva-updater/db-validation.json').exists(), 'no fabricated proof')

    def test_21_empty_ffmpeg_kept_empty_for_both_clients(self):
        with self.db() as conn:
            with conn.cursor() as cur: cur.execute("UPDATE vr_settings SET ffmpeg_dir='' WHERE id=1")
        try:
            for key in ('olduser','user'):
                self.check(self.api(key,'/api/tools/video-review/settings').status_code == 200,'empty shared path remains usable')
            with self.db() as conn:
                with conn.cursor() as cur:
                    cur.execute('SELECT ffmpeg_dir FROM vr_settings WHERE id=1');self.check(cur.fetchone()[0]=='','no workstation writeback')
        finally:
            with self.db() as conn:
                with conn.cursor() as cur:cur.execute('UPDATE vr_settings SET ffmpeg_dir=%s WHERE id=1',('/Users/TEST-admin-only/ffmpeg',))

    def test_22_admin_models_and_default_parameters(self):
        response=self.api('admin','/api/tools/video-review/settings/models','POST',{})
        self.check(response.status_code==200 and 'TEST-vision-model' in response.json().get('items',[]),'admin models')
        response=self.api('admin','/api/tools/video-review/settings','PATCH',{'default_mode':'low','default_blooper':False})
        self.check(response.status_code==200,'admin defaults save')
        try:
            for key in ('olduser','user'):
                data=self.api(key,'/api/tools/video-review/settings').json()
                self.check(data.get('default_mode')=='low' and data.get('default_blooper') is False,'shared defaults visible')
        finally:self.api('admin','/api/tools/video-review/settings','PATCH',{'default_mode':'balanced','default_blooper':True})

    def test_23_unlogged_config_edit_is_rejected(self):
        import requests
        before=self.snapshot_config()
        for path in ('/api/tools/xmp-creative/settings','/api/tools/video-review/settings'):
            response=requests.patch('http://127.0.0.1:13380'+path,json={},timeout=5)
            self.check(response.status_code in (401,403),'guest config mutation')
        self.check(self.snapshot_config()==before,'guest settings unchanged')

    def test_24_common_field_types_defaults_indexes_and_collation(self):
        old=read_json(self.work/'eva_acceptance_legacy-inventory.json');new=self.get_inventory()
        before={(row[0],row[1]):row[2:] for row in old['columns']};after={(row[0],row[1]):row[2:] for row in new['columns']}
        self.check(all(after.get(key)==value for key,value in before.items()),'common column contracts')
        self.check(all(row in new['indexes'] for row in old['indexes']),'common indexes')
        self.check(all(row in new['foreign_keys'] for row in old['foreign_keys']),'common foreign keys')
        self.check(all(row[3]=='utf8mb4_0900_ai_ci' for row in new['tables']),'table collation')

    def test_25_company_api_secrets_survive_all_clients(self):
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT api_key,api_base_url,model_name FROM vr_settings WHERE id=1')
                self.check(cur.fetchone()==('TEST-team-vision-key',self.stub.base+'/v1','TEST-vision-model'),'video config retained')
                cur.execute('SELECT client_id,client_secret,api_base,folder_type,schedule_enabled FROM xc_settings WHERE id=1')
                self.check(cur.fetchone()==('TEST-team-xmp-id','TEST-team-xmp-secret',self.stub.base,2,0),'XMP config retained')

    def test_26_safe_clients_have_same_effective_user_grants(self):
        old=self.api('olduser','/api/auth/me').json()['user'];new=self.api('user','/api/auth/me').json()['user']
        self.check(set(old['permissions'])==set(new['permissions']),'direct grant compatibility')
        self.check(not any(code in new['permissions'] for code in ('eva.account.manage','admin.users')),'no management escalation')

    def test_27_candidate2_recovery_settings_are_protected(self):
        import requests
        previous=prepare_update(SOURCE/'dist/releases/EvaDance-Upgrade-V1-2026.10.12.2-cbee7851e600.zip',
                                expected_sha256='5cb867809ca3bdbac566748afb06150b5d6f3f814fad4653a148e56ec2a3a845')
        root=self.work/'apps/candidate2'
        try:
            shutil.copytree(previous.package,root)
            self.report['candidate2_release_fingerprint']=previous.fingerprint
        finally:previous.close()
        shutil.copy2(self.roots['new']/'.env',root/'.env')
        write_json(root/'config.yaml',{});(root/'.eva-updater').mkdir(exist_ok=True)
        self.roots['candidate2']=root
        env={'PATH':os.environ.get('PATH',''),'HOME':os.environ.get('HOME',''),'LANG':'en_US.UTF-8','PYTHONPATH':str(SOURCE),
             'XDG_CACHE_HOME':str(self.work/'cache')}
        with (self.work/'candidate2-private-runtime.log').open('w') as log:
            (self.work/'candidate2-private-runtime.log').chmod(0o600)
            child=subprocess.Popen([sys.executable,str(SOURCE/'tools/eva_updater/acceptance/runtime_harness.py'),
                                   '--work',str(self.work),'--root',str(root),'--port','13384','--schema-sha256',self.schema],
                                    cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT)
        self.children.append(child);self.wait_ready(13384,child)
        session=requests.Session();session.trust_env=False
        response=session.post('http://127.0.0.1:13384/api/auth/login',json={'username':'testuser','password':self.password,'account_type':'user'},timeout=10)
        self.check(response.status_code==200,'previous candidate login')
        for module in ('xmp-creative','video-review'):
            response=session.patch('http://127.0.0.1:13384/api/tools/'+module+'/settings',json={},timeout=10)
            self.check(response.status_code==403,'previous candidate global edit rejected')
        historical=self.stub.base+'/v2/media/material/list'
        with self.db() as conn:
            with conn.cursor() as cur:cur.execute('UPDATE xc_settings SET api_base=%s WHERE id=1',(historical,))
        try:
            response=session.post('http://127.0.0.1:13384/api/tools/xmp-creative/crawl',json={'folder_ids':[42]},timeout=10)
            self.check(response.status_code==200,'previous candidate XMP submit');job=response.json()['job_id']
            deadline=time.monotonic()+25
            while time.monotonic()<deadline:
                data=session.get('http://127.0.0.1:13384/api/tools/xmp-creative/jobs/'+job,timeout=10).json()
                if data.get('status') in ('done','error'):break
                time.sleep(.2)
            self.check(data.get('status')=='done','previous candidate XMP sync')
            with self.db() as conn:
                with conn.cursor() as cur:
                    cur.execute('SELECT api_base FROM xc_settings WHERE id=1');self.check(cur.fetchone()[0]==historical,'no legacy normalization writeback')
        finally:
            session.close()
            with self.db() as conn:
                with conn.cursor() as cur:cur.execute('UPDATE xc_settings SET api_base=%s WHERE id=1',(self.stub.base,))

    def test_28_missing_rows_default_safely_then_admin_configures(self):
        # Dedicated instance only. This is synthetic fixture reset, never a production operation.
        with self.db() as conn:
            with conn.cursor() as cur:
                cur.execute('DELETE FROM xc_settings WHERE id=1');cur.execute('DELETE FROM vr_settings WHERE id=1')
        xmp=self.api('user','/api/tools/xmp-creative/settings').json()
        video=self.api('user','/api/tools/video-review/settings').json()
        self.check(not xmp.get('api_ready') and xmp.get('missing_config'),'missing row XMP state')
        self.check(not video.get('has_api_key') and video.get('missing_config'),'missing row video state')
        self.check(xmp.get('api_base')=='https://xmp-open.mobvista.com','new XMP row default root')
        self.check(video.get('ffmpeg_dir')=='','new video row has no workstation path')
        self.check(self.api('admin','/api/tools/xmp-creative/settings','PATCH',{
            'client_id':'TEST-team-xmp-id','client_secret':'TEST-team-xmp-secret','api_base':self.stub.base,
            'schedule_enabled':False,'folder_type':2}).status_code==200,'admin initial XMP config')
        self.check(self.api('admin','/api/tools/video-review/settings','PATCH',{
            'api_key':'TEST-team-vision-key','api_base_url':self.stub.base+'/v1','model_name':'TEST-vision-model'}).status_code==200,'admin initial video config')
        self.check(self.api('user','/api/tools/xmp-creative/settings').json().get('api_ready'),'colleague ready after XMP admin config')
        self.check(self.api('user','/api/tools/video-review/settings').json().get('api_ready'),'colleague ready after video admin config')

    @classmethod
    def cleanup(cls):
        for child in reversed(cls.children):
            if child.poll() is None:
                child.terminate()
                try: child.wait(timeout=15)
                except subprocess.TimeoutExpired: cls.report['child_shutdown_pending'] = True
        # npm supervisors may leave Vite descendants; use exact recorded PID identity, never default ports.
        from ..services import instance_processes, same_process
        for root in getattr(cls, 'roots', {}).values():
            for identity in instance_processes(root):
                if same_process(identity):
                    os.kill(identity['pid'], __import__('signal').SIGTERM)
        if cls.stub: cls.report['provider_calls'] = cls.stub.calls; cls.stub.stop()
        if cls.instance: cls.instance.stop()
        for kind in ('old','new','candidate2'):
            path=cls.work/(kind+'-sql-audit.json')
            if path.exists():
                counts=read_json(path);cls.report[kind+'_sql_audit']=counts
                cls.report[kind+'_ddl_execute_count']=sum(counts.get('execute:'+verb,0) for verb in ('DROP','ALTER','CREATE','TRUNCATE'))
        if cls.release: cls.release.close()
        cls.report['mysql_stopped'] = bool(cls.instance and cls.instance.process and cls.instance.process.poll() is not None)
        cls.report['schema_sha256'] = getattr(cls, 'schema', None)
        cls.report['formal_production_attestation'] = False
        if cls.work.exists(): write_json(cls.work/'real-integration.json', cls.report, 0o644)


def main():
    global WORK, AUTHORIZED, BUNDLE, BUNDLE_SHA
    parser = argparse.ArgumentParser(); parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--bundle',type=Path);parser.add_argument('--sha256')
    parser.add_argument('--authorized-extra-instance', action='store_true'); args = parser.parse_args()
    WORK, AUTHORIZED = args.work, args.authorized_extra_instance
    BUNDLE, BUNDLE_SHA = args.bundle, args.sha256
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RealDatabaseIntegration)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    path = WORK/'real-integration.json'
    if path.exists():
        report = read_json(path); report.update(tests_run=result.testsRun, passed=result.testsRun-len(result.failures)-len(result.errors),
                                               failures=len(result.failures), errors=len(result.errors),
                                               isolated_acceptance_passed=result.wasSuccessful())
        failed = {test._testMethodName for test, _ in result.failures + result.errors if hasattr(test,'_testMethodName')}
        for check in report['checks']: check['passed'] = check['test'] not in failed
        write_json(path,report,0o644)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__': raise SystemExit(main())
