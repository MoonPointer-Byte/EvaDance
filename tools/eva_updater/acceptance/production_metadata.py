"""Explicitly authorized metadata-only export; no backend import or business SELECT.

Uses V1's unmodified fingerprint inventory. Connection secrets stay in the existing
env file and are never copied into the isolated instance or written to evidence.
"""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlparse, unquote
from ..common import write_json, UpdateError
from ..database import SCHEMA_QUERIES, schema_digest


def config(path):
    values = {}
    for line in path.read_text().splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            k, v = line.split('=', 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    dsn = values.get('MYSQL_DSN') or values.get('EVA_MYSQL_DSN')
    if dsn:
        p = urlparse(dsn)
        if p.scheme not in ('mysql', 'mysql+pymysql'): raise UpdateError('Invalid DSN')
        cfg = dict(host=p.hostname, port=p.port or 3306, user=unquote(p.username or ''),
                   password=unquote(p.password or ''), database=p.path.lstrip('/'))
    else:
        cfg = dict(host=values['MYSQL_HOST'], port=int(values.get('MYSQL_PORT', 3306)),
                   user=values['MYSQL_USER'], password=values.get('MYSQL_PASSWORD', ''),
                   database=values['MYSQL_DATABASE'])
    if (cfg['host'], cfg['port'], cfg['database']) != ('172.16.42.102', 3306, 'tool_platform'):
        raise UpdateError('Refusing any endpoint outside the explicit metadata authorization')
    return cfg


def export(env, output, authorized=False):
    if not authorized: raise UpdateError('Metadata authorization required')
    if output.exists(): raise UpdateError('Refusing to overwrite previous evidence')
    output.mkdir(parents=True, mode=0o700)
    output.chmod(0o700)
    import pymysql
    conn = pymysql.connect(**config(env), connect_timeout=5, read_timeout=15, write_timeout=5,
                           autocommit=True, local_infile=False)
    queries = []
    def fetch(cur, query):
        # These are all server metadata SELECT/SHOW, never a configurable SQL input.
        if not query.startswith(('SELECT ', 'SHOW CREATE TABLE ', 'SHOW CREATE VIEW ')):
            raise UpdateError('Not metadata SELECT/SHOW')
        cur.execute(query); queries.append(query)
        return [[str(v) if v is not None else None for v in row] for row in cur.fetchall()]
    try:
        with conn.cursor() as cur:
            version = fetch(cur, 'SELECT VERSION(),@@version,@@version_comment,@@version_compile_os,@@version_compile_machine,@@character_set_server,@@collation_server,DATABASE()')[0]
            inventory = {label: fetch(cur, q) for label, q in SCHEMA_QUERIES.items()}
            create = {}
            for name, kind, *_ in inventory['tables']:
                if not re.fullmatch(r'[A-Za-z0-9_]+', name): raise UpdateError('Unexpected metadata identifier')
                stmt = ('SHOW CREATE VIEW ' if kind == 'VIEW' else 'SHOW CREATE TABLE ') + '`' + name + '`'
                create[name] = fetch(cur, stmt)[0][1]
            extras = {}
            extras['checks'] = fetch(cur, 'SELECT tc.TABLE_NAME,tc.CONSTRAINT_NAME,cc.CHECK_CLAUSE FROM information_schema.TABLE_CONSTRAINTS tc JOIN information_schema.CHECK_CONSTRAINTS cc ON tc.CONSTRAINT_SCHEMA=cc.CONSTRAINT_SCHEMA AND tc.CONSTRAINT_NAME=cc.CONSTRAINT_NAME WHERE tc.TABLE_SCHEMA=DATABASE() ORDER BY tc.TABLE_NAME,tc.CONSTRAINT_NAME')
            extras['triggers'] = fetch(cur, 'SELECT TRIGGER_NAME,EVENT_MANIPULATION,EVENT_OBJECT_TABLE,ACTION_TIMING FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() ORDER BY TRIGGER_NAME')
            # Server OS version is also recorded to distinguish VERSION() from @@version_compile_os.
            result = dict(zip(('version_function','version_variable','version_comment','compile_os','compile_machine','charset','collation','database'), version))
            result.update(schema_sha256=schema_digest(inventory), objects=len(inventory['tables']),
                          tables=sum(r[1]=='BASE TABLE' for r in inventory['tables']),
                          views=[r[0] for r in inventory['tables'] if r[1]=='VIEW'],
                          endpoint='172.16.42.102:3306', metadata_only=True, business_queries=0,
                          writes=0, secrets_exported=False, authorization='User message: production read-only metadata comparison')
            write_json(output/'inventory.json', inventory)
            write_json(output/'create-metadata.json', create)
            write_json(output/'extra-metadata.json', extras)
            write_json(output/'query-audit.json', queries)
            write_json(output/'metadata-summary.json', result, 0o644)
            return result
    finally: conn.close()


if __name__ == '__main__':
    p=argparse.ArgumentParser(); p.add_argument('--env',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--authorized-metadata',action='store_true');a=p.parse_args()
    try: print(json.dumps(export(a.env,a.output,a.authorized_metadata),ensure_ascii=False))
    except Exception as exc:
        # PyMySQL errors can contain user/host or values: print only class and numeric code.
        print(json.dumps({'error_type':type(exc).__name__,'mysql_code':exc.args[0] if exc.args and isinstance(exc.args[0],int) else None}))
        raise SystemExit(1)
