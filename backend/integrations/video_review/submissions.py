"""Local durable submission receipts. No shared schema migration, no automatic paid retry."""
import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path


def _db(root):
    path = Path(root) / 'submission_receipts.sqlite3'
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute('CREATE TABLE IF NOT EXISTS receipts(owner TEXT, request_id TEXT, fingerprint TEXT, state TEXT, response TEXT, created REAL, PRIMARY KEY(owner,request_id))')
    path.chmod(0o600)
    return conn


def validate_id(request_id):
    if not re.fullmatch(r'[a-f0-9-]{32,36}', str(request_id or '')):
        raise ValueError('无效的提交编号，请更新插件')


def lookup(root, owner, request_id):
    validate_id(request_id)
    with closing(_db(root)) as db, db:
        row = db.execute('SELECT state,response FROM receipts WHERE owner=? AND request_id=?', (str(owner), request_id)).fetchone()
    return {'state': row[0], 'result': json.loads(row[1] or '{}')} if row else {'state': 'not_found'}


def begin(root, owner, request_id, payload):
    validate_id(request_id)
    fingerprint = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    with closing(_db(root)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT fingerprint,state,response FROM receipts WHERE owner=? AND request_id=?', (str(owner), request_id)).fetchone()
        if row:
            if row[0] != fingerprint: raise ValueError('提交编号已被用于其他内容，不能重复使用')
            if row[1] == 'accepted': return json.loads(row[2])
            raise ValueError('此提交已接收或结果尚待确认；不会再次启动模型，请检查近期任务')
        db.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?)', (str(owner), request_id, fingerprint, 'pending', None, time.time()))
    return None


def finish(root, owner, request_id, state, response):
    with closing(_db(root)) as db, db:
        db.execute('UPDATE receipts SET state=?,response=? WHERE owner=? AND request_id=?', (state, json.dumps(response, ensure_ascii=False), str(owner), request_id))


def authorizes_guest_job(root, request_id, job_id):
    """A random submission UUID is a per-job read/cancel capability, never a URL token."""
    import hmac
    if not isinstance(job_id, str) or not re.fullmatch(r'[a-f0-9]{16}', job_id):
        return False
    try:
        receipt = lookup(root, None, request_id)
    except (ValueError, TypeError):
        return False
    actual = receipt.get('result', {}).get('job_id')
    return receipt.get('state') == 'accepted' and isinstance(actual, str) and hmac.compare_digest(actual, job_id)
