"""Isolated real backend harness: fake PyMySQL transport, no network database access."""
from __future__ import annotations
import hashlib
import json
import os
import re
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
port = int(sys.argv[2])
sys.path.insert(0, str(root))
import pymysql

# Schema inventory from packaged SQL and source; data are entirely synthetic.
columns = {}
for path in [*root.glob('database/*.sql'), *root.glob('backend/**/*.py')]:
    content = path.read_text(encoding='utf-8')
    for match in re.finditer(r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?\s*\((.*?)\)\s*(?:ENGINE|\"\"\")', content, re.I | re.S):
        names = set()
        for line in match[2].splitlines():
            m = re.match(r'\s*`?(\w+)`?\s+(?:INT|BIGINT|VARCHAR|TEXT|JSON|TINYINT|DATETIME|DATE|DECIMAL|FLOAT|DOUBLE|CHAR|TIMESTAMP)', line, re.I)
            if m:
                names.add(m[1])
        columns.setdefault(match[1], set()).update(names)
    for match in re.finditer(r'ALTER\s+TABLE\s+`?(\w+)`?\s+ADD\s+COLUMN\s+`?(\w+)`?', content, re.I):
        columns.setdefault(match[1], set()).add(match[2])
columns.setdefault('vr_settings', set()).update({'use_system_proxy', 'allow_risky_ssl_fallback', 'max_concurrent'})
columns.setdefault('se_settings', set()).add('asr_provider')
ordered = [[table, column, 'text', 'YES', None, '', 'utf8mb4', 'utf8mb4_0900_ai_ci', ''] for table in sorted(columns) for column in sorted(columns[table])]
from tools.eva_updater.database import schema_digest
tables = [[t, 'BASE TABLE', 'InnoDB', 'utf8mb4_0900_ai_ci'] for t in sorted(columns)]
schema = schema_digest({'columns': ordered, 'tables': tables, 'indexes': [], 'foreign_keys': []})
(root / '.eva-updater').mkdir(exist_ok=True)
(root / '.eva-updater/db-validation.json').write_text(json.dumps({
    'schema_sha256': schema, 'isolated_test_passed': True, 'administrator': 'Mock only',
    'evidence': 'synthetic PyMySQL transport, never shared MySQL', 'release_fingerprint': 'mock'}))
(root / '.eva-updater/installed-release.json').write_text(json.dumps({
    'manifest': {'database': {'mode': 'administrator_validated_no_ddl'}}, 'release_fingerprint': 'mock'}))
(root / '.eva-updater/maintenance').touch()
(root / 'data/tools/video-review/uploads').mkdir(parents=True, exist_ok=True)
(root / 'data/tools/video-review/uploads/keep.mp4').write_bytes(b'sentinel-upload')
(root / 'data/tools/video-review/reports').mkdir(parents=True, exist_ok=True)
(root / 'data/tools/video-review/reports/keep.xlsx').write_bytes(b'sentinel-report')

class MockCursor(pymysql.cursors.DictCursor):
    def _query(self, sql):
        self.rowcount = 1; self.lastrowid = 0; self.rownumber = 0
        if 'information_schema.COLUMNS' in sql and 'COUNT' not in sql:
            self._rows = [dict(zip(('TABLE_NAME', 'COLUMN_NAME', 'COLUMN_TYPE', 'IS_NULLABLE', 'COLUMN_DEFAULT', 'EXTRA', 'CHARACTER_SET_NAME', 'COLLATION_NAME', 'GENERATION_EXPRESSION'), row)) for row in ordered]
        elif 'information_schema.TABLES' in sql:
            self._rows = [dict(zip(('TABLE_NAME', 'TABLE_TYPE', 'ENGINE', 'TABLE_COLLATION'), row)) for row in tables]
        elif 'information_schema.STATISTICS' in sql or 'information_schema.KEY_COLUMN_USAGE' in sql:
            self._rows = []
        elif 'COUNT' in sql:
            self._rows = [{'c': 1, 'COUNT(*)': 1}]
        elif 'FROM' not in sql.upper():
            self._rows = [{'ok': 1, 'db': 'mock_only'}]
        elif 'SELECT' in sql.upper():
            self._rows = [{'id': 1, 'code': 'mock_source', 'name': 'mock', 'enabled': 0,
                           'fact_table': 'bi_satori_dash_135', 'schema_kind': 'spend', 'dashboard_url': 'mock://dashboard',
                           'source_code': 'mock_source', 'sync_cron': '0 7 * * *', 'push_cron': '30 8 * * *',
                           'default_recipients_json': '[]', 'api_key': '', 'api_base_url': '', 'model_name': '',
                           'satori_base_url': 'https://satori-bi.shortswave.com', 'satori_email': '', 'satori_password': '', 'satori_session_cookie': '',
                           'settings_json': '{}', 'feishu_app_id': '', 'feishu_app_secret': '',
                           'ffmpeg_dir': '/opt/homebrew/bin', 'use_system_proxy': 0, 'schedule_enabled': 0, 'asr_provider': 'mock'}]
        else:
            # Reaching transport with shared DB writes during maintenance is a test failure.
            raise AssertionError('Mock transport rejected non-SELECT: ' + sql.split()[0])
        self.description = [('mock', None, None, None, None, None, None)]
        return self.rowcount

class MockConnection:
    encoding = 'utf8'; literal = staticmethod(repr); escape = staticmethod(lambda v, mapping=None: repr(v))
    def cursor(self): return MockCursor(self)
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass

pymysql.connect = lambda **kwargs: MockConnection()
os.environ.update(EVA_UPDATER_ROOT=str(root), DRAMA_DISABLE_LEGACY_BOOTSTRAP='1', EVA_ADMIN_RESET_PASSWORD='0')
from tools.eva_updater.client_runtime import make_app
if os.environ.get('EVA_MOCK_FAIL_INIT') == '1':
    import backend.startup
    def failure(): raise RuntimeError('Synthetic initialization failure')
    backend.startup._steps = lambda: [('synthetic_failure', failure)]
import uvicorn
uvicorn.run(make_app(root), host='127.0.0.1', port=port, log_level='warning')
