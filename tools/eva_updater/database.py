"""Read-only MySQL inventory and explicit administrator compatibility attestation.

No backend import, initialization, migrations, DDL, or credential logging.
"""
from __future__ import annotations

import json
from pathlib import Path

from .common import UpdateError, read_json
from .dependencies import run


def validate_approval(manifest, fingerprint, root: Path, inventory, *, _checked_at=None):
    """Upgrade authorization stays time limited; historical checks are internal only."""
    from datetime import datetime, timezone
    from .common import sha256
    path = root / '.eva-updater/db-validation.json'
    if not path.is_file():
        raise UpdateError('此发布需要管理员先完成隔离数据库兼容性测试，并提供 db-validation.json（见使用说明）；已在停止服务前拦截')
    approval = read_json(path)
    if (approval.get('release_fingerprint') != fingerprint
        or approval.get('schema_sha256') != inventory['schema_sha256']
        or approval.get('isolated_test_passed') is not True
        or not approval.get('evidence') or not approval.get('administrator')):
        raise UpdateError('管理员兼容性记录与本次发布/数据库结构不匹配，请重新验证')
    strict = manifest.get('database', {}).get('approval_format', 1) >= 2
    now = _checked_at or datetime.now(timezone.utc)
    def timestamp(key):
        try:
            value = datetime.fromisoformat(approval[key].replace('Z', '+00:00'))
            if value.tzinfo is None:
                raise ValueError('timezone required')
            return value
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise UpdateError('兼容性记录缺少有效的带时区时间') from exc
    if strict or 'expires_at' in approval:
        if timestamp('expires_at') <= now:
            raise UpdateError('兼容性验证记录已过期，请重新验证')
    if strict:
        issued, expiry = timestamp('issued_at'), timestamp('expires_at')
        if issued > now or expiry <= issued or (expiry - issued).total_seconds() > 30 * 86400:
            raise UpdateError('兼容性记录有效期无效，最长允许 30 天')
        if approval.get('administrator_confirmed') is not True:
            raise UpdateError('需要真实管理员确认验收结果')
        evidence = Path(approval['evidence']).expanduser()
        if not evidence.is_absolute():
            evidence = root / evidence
        if not evidence.is_file() or sha256(evidence) != approval.get('evidence_sha256'):
            raise UpdateError('兼容性证据缺失或摘要不匹配')
        report = read_json(evidence)
        if (report.get('real_mysql') is not True or report.get('acceptance_passed') is not True
            or report.get('production_schema_match') is not True
            or report.get('release_fingerprint') != fingerprint
            or report.get('schema_sha256') != inventory['schema_sha256']
            or report.get('production_schema_sha256') != inventory['schema_sha256']):
            raise UpdateError('真实数据库测试/生产结构一致性证据未达到验收标准')
    return approval


def validate_startup_approval(manifest, fingerprint, root: Path, inventory):
    """Only a committed installation may retain its original compatibility approval."""
    from datetime import datetime, timezone
    from .common import object_hash, safe_path, sha256
    try:
        return validate_approval(manifest, fingerprint, root, inventory)
    except UpdateError as exc:
        if (str(exc) != '兼容性验证记录已过期，请重新验证'
            or manifest.get('database', {}).get('startup_receipt_format') != 1):
            raise
    try:
        receipt = read_json(root / '.eva-updater/compatibility-receipt.json')
        transaction = receipt['transaction_id']
        if not isinstance(transaction, str) or not transaction or '/' in transaction or '\\' in transaction or transaction in ('.', '..'):
            raise ValueError('transaction')
        backup = safe_path(root, '.eva-updater/backups/' + transaction)
        journal = read_json(backup / 'transaction.json')
        contract = read_json(backup / 'new-installed-release.json')
        checked = datetime.fromisoformat(receipt['validated_at'])
        if (checked.tzinfo is None or checked > datetime.now(timezone.utc)
            or checked.timestamp() < journal['started']
            or receipt.get('format') != 1 or receipt.get('root') != str(root.resolve())
            or receipt.get('release_fingerprint') != fingerprint
            or receipt.get('schema_sha256') != inventory['schema_sha256']
            or receipt.get('approval_sha256') != sha256(root / '.eva-updater/db-validation.json')
            or journal.get('phase') != 'committed' or journal.get('id') != transaction
            or journal.get('root') != str(root.resolve())
            or journal.get('compatibility_receipt_sha256') != sha256(root / '.eva-updater/compatibility-receipt.json')
            or contract.get('release_fingerprint') != fingerprint
            or contract.get('manifest') != manifest or object_hash(manifest) != fingerprint):
            raise ValueError('committed receipt mismatch')
        # All admin, evidence, schema and original validity checks still apply.
        return validate_approval(manifest, fingerprint, root, inventory, _checked_at=checked)
    except (OSError, KeyError, ValueError, TypeError, UpdateError) as exc:
        raise UpdateError('证明已过期且缺少匹配的成功安装兼容性记录；请管理员重新签发，不能用于新升级') from exc

SCHEMA_QUERIES = {
    'columns': 'SELECT TABLE_NAME,COLUMN_NAME,COLUMN_TYPE,IS_NULLABLE,COLUMN_DEFAULT,EXTRA,CHARACTER_SET_NAME,COLLATION_NAME,GENERATION_EXPRESSION FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,ORDINAL_POSITION',
    'tables': 'SELECT TABLE_NAME,TABLE_TYPE,ENGINE,TABLE_COLLATION FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME',
    'indexes': 'SELECT TABLE_NAME,INDEX_NAME,NON_UNIQUE,SEQ_IN_INDEX,COLUMN_NAME,SUB_PART,INDEX_TYPE FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,INDEX_NAME,SEQ_IN_INDEX',
    'foreign_keys': 'SELECT k.TABLE_NAME,k.CONSTRAINT_NAME,k.COLUMN_NAME,k.REFERENCED_TABLE_NAME,k.REFERENCED_COLUMN_NAME,r.UPDATE_RULE,r.DELETE_RULE FROM information_schema.KEY_COLUMN_USAGE k JOIN information_schema.REFERENTIAL_CONSTRAINTS r ON k.CONSTRAINT_SCHEMA=r.CONSTRAINT_SCHEMA AND k.CONSTRAINT_NAME=r.CONSTRAINT_NAME AND k.TABLE_NAME=r.TABLE_NAME WHERE k.TABLE_SCHEMA=DATABASE() ORDER BY k.TABLE_NAME,k.CONSTRAINT_NAME,k.ORDINAL_POSITION',
}


def schema_digest(inventory):
    from .common import object_hash
    return object_hash(inventory)


PROBE = r'''
import sys,json,hashlib,re
from pathlib import Path
from urllib.parse import urlparse,unquote
import pymysql
values={}
# Same quoted KEY=VALUE format used by the client installer; never shell-source this file.
for line in Path(sys.argv[1]).read_text(encoding='utf-8').splitlines():
    line=line.strip()
    if not line or line.startswith('#') or '=' not in line: continue
    k,v=line.split('=',1); values[k.strip()]=v.strip().strip('"').strip("'")
dsn=values.get('MYSQL_DSN') or values.get('EVA_MYSQL_DSN')
if dsn:
    p=urlparse(dsn)
    if p.scheme not in ('mysql','mysql+pymysql'): raise ValueError('dsn')
    cfg=dict(host=p.hostname,port=p.port or 3306,user=unquote(p.username or ''),
             password=unquote(p.password or ''),database=p.path.lstrip('/'))
else:
    if not all(values.get(k) for k in ('MYSQL_HOST','MYSQL_USER','MYSQL_DATABASE')): raise ValueError('config')
    cfg=dict(host=values['MYSQL_HOST'],port=int(values.get('MYSQL_PORT','3306')),
             user=values['MYSQL_USER'],password=values.get('MYSQL_PASSWORD',''),database=values['MYSQL_DATABASE'])
conn=pymysql.connect(**cfg,connect_timeout=5,read_timeout=5,write_timeout=5)
try:
    with conn.cursor() as c:
        inventory={}
        for label,query in json.loads(sys.argv[2]).items():
            c.execute(query)
            inventory[label]=[[str(v) if v is not None else None for v in row] for row in c.fetchall()]
        rows=inventory['columns']
        schema=hashlib.sha256(json.dumps(inventory,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        columns={}
        for row in rows: columns.setdefault(row[0],set()).add(row[1])
        active=[]
        for table in ('vr_jobs','ve_jobs','se_jobs','ph_jobs','xc_jobs','sch_jobs','ap_push_runs','da_sync_runs','dw_edit_jobs','ag_runs'):
            if 'status' not in columns.get(table,set()): continue
            c.execute('SELECT COUNT(*) FROM `'+table+'` WHERE status IN (%s,%s,%s,%s)', ('running','pending','queued','uploading'))
            if int(c.fetchone()[0]): active.append(table)
        print(json.dumps({'schema_sha256':schema,'active_tables':active,'tables':sorted(columns)}))
finally: conn.close()
'''


def inspect_database(root: Path, python: str):
    if not (root / '.env').is_file():
        raise UpdateError('缺少 .env；不会重新运行安装脚本生成配置')
    result = run([python, '-c', PROBE, root / '.env', json.dumps(SCHEMA_QUERIES)], timeout=45)
    if result.returncode:
        raise UpdateError('无法只读验证共享 MySQL；请管理员检查网络、配置和读取权限。未执行初始化')
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise UpdateError('数据库只读检查返回无效结果') from exc


def validate_database(release, root: Path, inventory):
    if inventory.get('active_tables'):
        raise UpdateError('检测到当前有审核或后台任务正在运行，请等待完成后升级。共享库任务也会保守阻止升级')
    policy = release.manifest.get('database', {})
    if policy.get('mode') != 'administrator_validated_no_ddl':
        raise UpdateError('未验证的数据库兼容策略，拒绝升级')
    return validate_approval(release.manifest, release.fingerprint, root, inventory)


def sql_action(sql: str, columns: dict[str, set[str]], *, read_only=False) -> str:
    """Reject all DDL; only skip already-satisfied CREATE/ADD COLUMN assertions."""
    import re
    value = re.sub(r'/\*.*?\*/|--[^\n]*(?:\n|$)', ' ', sql, flags=re.S).strip()
    if ';' in value.rstrip(';') or '/*!' in sql:
        raise UpdateError('客户端禁止多语句和可执行注释')
    create = re.match(r'CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`?([\w]+)`?', value, re.I)
    if create:
        if create.group(1) in columns:
            return 'skip'
        raise UpdateError('共享数据库缺表，需要管理员兼容性验证')
    alter = re.match(r'ALTER\s+TABLE\s+`?(\w+)`?\s+ADD\s+COLUMN\s+`?(\w+)`?', value, re.I)
    if alter and alter.group(2) in columns.get(alter.group(1), set()):
        return 'skip'
    first = value.split(None, 1)[0].upper() if value else ''
    if first in {'CREATE', 'ALTER', 'DROP', 'TRUNCATE', 'GRANT', 'REVOKE', 'RENAME', 'CALL', 'LOAD'}:
        raise UpdateError('升级客户端禁止数据库结构/权限变更')
    if re.search(r'\b(?:OUTFILE|DUMPFILE|INFILE)\b', value, re.I):
        raise UpdateError('客户端禁止 SQL 文件读写')
    if first == 'SET':
        # Match a single whole assignment; a safe prefix cannot authorize GLOBAL or a second assignment.
        allowed = r"SET\s+(?:NAMES\s+['\"]?\w+['\"]?(?:\s+COLLATE\s+['\"]?\w+['\"]?)?|(?:SESSION\s+)?(?:AUTOCOMMIT|SQL_MODE|TIME_ZONE)\s*=\s*(?:[01]|'[^']*'|\"[^\"]*\"))\s*;?"
        if not re.fullmatch(allowed, value, re.I):
            raise UpdateError('客户端禁止修改数据库全局设置/密码或多项 SET')
    if first not in {'SELECT', 'SHOW', 'DESCRIBE', 'EXPLAIN', 'SET', 'BEGIN', 'COMMIT', 'ROLLBACK',
                     'INSERT', 'UPDATE', 'DELETE', 'REPLACE'}:
        raise UpdateError('不支持的客户端 SQL')
    if read_only and first not in {'SELECT', 'SHOW', 'DESCRIBE', 'EXPLAIN', 'SET', 'BEGIN', 'COMMIT', 'ROLLBACK'}:
        raise UpdateError('升级健康验证期间禁止共享数据库写入')
    return 'execute'
