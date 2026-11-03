"""Opt-in engine/schema probe, not a full business acceptance or administrator proof."""
from __future__ import annotations
import argparse
import secrets
from pathlib import Path
from .fixtures import prepare_schema
from .isolated_mysql import IsolatedMySQL
from ..common import UpdateError, write_json, sha256
from ..database import SCHEMA_QUERIES, schema_digest, sql_action
from ..release import prepare_update


def inspect(connection):
    inventory = {}
    with connection.cursor() as cursor:
        for label, query in SCHEMA_QUERIES.items():
            cursor.execute(query)
            inventory[label] = [[str(v) if v is not None else None for v in row] for row in cursor.fetchall()]
    return inventory


def run(bundle, digest, old, work, binary, *, authorized=False):
    if not authorized:
        raise UpdateError('未获额外 MySQL 实例授权：仅可静态准备，不启动。取得用户授权后才能使用 --authorized-extra-instance')
    work = work.resolve()
    if work.exists(): raise UpdateError('真实隔离测试必须使用新的工作目录')
    release = prepare_update(bundle, expected_sha256=digest)
    instance = IsolatedMySQL(work, binary)
    report = {'real_mysql': False, 'acceptance_passed': False, 'production_schema_match': False,
              'production_schema_sha256': None, 'schema_sha256': None,
              'release_fingerprint': release.fingerprint, 'scope': 'real MySQL engine/schema probe only',
              'business_tests': 'NOT RUN', 'checks': {}, 'operations': []}
    try:
        instance.start(authorized=True)
        report['real_mysql'] = True; report['instance'] = instance.identity
        # Only this new, identity-verified instance. No source migrations or resets.
        for database, root in [('eva_acceptance_legacy', old), ('eva_acceptance_target', release.package)]:
            ddl = prepare_schema(root, work / (database + '-reviewed.sql'))
            with instance.connect() as conn:
                with conn.cursor() as cursor:
                    cursor.execute(f'CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci')
            with instance.connect(database) as conn:
                with conn.cursor() as cursor:
                    for statement in ddl:
                        cursor.execute(statement)
                        report['operations'].append({'database': database, 'action': 'CREATE TABLE',
                                                     'statement_sha256': __import__('hashlib').sha256(statement.encode()).hexdigest()})
                inventory = inspect(conn)
            write_json(work / (database + '-inventory.json'), inventory, 0o644)
            report['checks'][database] = {'tables': len(inventory['tables']), 'schema_sha256': schema_digest(inventory)}
            if database == 'eva_acceptance_target': report['schema_sha256'] = schema_digest(inventory)
        client = dict(instance.client_credentials)
        import pymysql
        with pymysql.connect(**client) as conn:
            inventory = inspect(conn)
            columns = {}
            for row in inventory['columns']: columns.setdefault(row[0], set()).add(row[1])
            # Forbidden statements are never sent, even to the test DB.
            blocked = []
            for statement in ('DROP TABLE users', 'ALTER TABLE users DROP COLUMN id',
                              'CREATE DATABASE forbidden', 'SET AUTOCOMMIT=1, GLOBAL read_only=0'):
                try: sql_action(statement, columns)
                except UpdateError: blocked.append(statement.split()[0])
            report['checks']['ddl_guard_rejected'] = len(blocked) == 4
            with conn.cursor() as cursor:
                cursor.execute('SHOW GRANTS')
                grants = ' '.join(str(row[0]) for row in cursor.fetchall()).upper()
            report['checks']['client_has_no_ddl_grant'] = not any(token in grants for token in ('ALL PRIVILEGES', 'CREATE', 'ALTER', 'DROP'))
        report['engine_probe_passed'] = (report['checks']['ddl_guard_rejected']
                                          and report['checks']['client_has_no_ddl_grant'])
    except BaseException as exc:
        report['engine_probe_passed'] = False; report['error_type'] = type(exc).__name__
        raise
    finally:
        try: instance.stop()
        finally:
            release.close()
            write_json(work / 'engine-probe.json', report, 0o644)
    return report


def main():
    parser = argparse.ArgumentParser(description='仅在用户授权后运行；不会生成正式通过证明')
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--legacy', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--mysqld', type=Path, default=Path('/opt/homebrew/opt/mysql@8.4/bin/mysqld'))
    parser.add_argument('--authorized-extra-instance', action='store_true')
    args = parser.parse_args()
    try:
        report = run(args.bundle, args.sha256, args.legacy, args.work, args.mysqld,
                     authorized=args.authorized_extra_instance)
        print('真实 MySQL 引擎检查完成。仅结构探测，不代表业务验收或生产共库通过。')
        return 0 if report.get('engine_probe_passed') else 1
    except Exception as exc:
        print('隔离测试未完成；错误类型：' + type(exc).__name__ + '。凭据与原始 SQL 异常未输出。')
        return 1


if __name__ == '__main__': raise SystemExit(main())
