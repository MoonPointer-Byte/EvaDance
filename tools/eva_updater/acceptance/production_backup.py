"""Explicitly authorized administrator backup and isolated restore, standalone on Mac mini.

Payload, credentials and row digests never leave private directories. Public output
contains only operation metadata/booleans. No application imports or service signals.
"""
import argparse
import collections
import decimal
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from urllib.parse import urlparse, unquote

PROJECT=Path('/Volumes/1T移动硬盘/Project0901/EvaDance')
PRIVATE=Path('/Users/apple/.eva-admin-backups')
BINARY=Path('/opt/homebrew/opt/mysql/bin/mysqld')
DUMP=Path('/opt/homebrew/opt/mysql/bin/mysqldump')
MYSQL=Path('/opt/homebrew/opt/mysql/bin/mysql')
EXPECTED_SCHEMA='74d40d27ea2787d1d51b5235bef1eb0d3034d745e4d6f46729707f5eab5862ec'
QUERIES={
 'columns':'SELECT TABLE_NAME,COLUMN_NAME,COLUMN_TYPE,IS_NULLABLE,COLUMN_DEFAULT,EXTRA,CHARACTER_SET_NAME,COLLATION_NAME,GENERATION_EXPRESSION FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,ORDINAL_POSITION',
 'tables':'SELECT TABLE_NAME,TABLE_TYPE,ENGINE,TABLE_COLLATION FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME',
 'indexes':'SELECT TABLE_NAME,INDEX_NAME,NON_UNIQUE,SEQ_IN_INDEX,COLUMN_NAME,SUB_PART,INDEX_TYPE FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,INDEX_NAME,SEQ_IN_INDEX',
 'foreign_keys':'SELECT k.TABLE_NAME,k.CONSTRAINT_NAME,k.COLUMN_NAME,k.REFERENCED_TABLE_NAME,k.REFERENCED_COLUMN_NAME,r.UPDATE_RULE,r.DELETE_RULE FROM information_schema.KEY_COLUMN_USAGE k JOIN information_schema.REFERENTIAL_CONSTRAINTS r ON k.CONSTRAINT_SCHEMA=r.CONSTRAINT_SCHEMA AND k.CONSTRAINT_NAME=r.CONSTRAINT_NAME AND k.TABLE_NAME=r.TABLE_NAME WHERE k.TABLE_SCHEMA=DATABASE() ORDER BY k.TABLE_NAME,k.CONSTRAINT_NAME,k.ORDINAL_POSITION',
}
NUMERIC={'tinyint','smallint','mediumint','int','integer','bigint','decimal','numeric','float','double','real'}
INSERT=re.compile(rb'^INSERT INTO `([A-Za-z0-9_]+)` \((`[A-Za-z0-9_]+`(?:, `[A-Za-z0-9_]+`)*)\) VALUES \((.*)\);$')
MOD=1<<256

class BackupError(RuntimeError): pass

def stamp():return datetime.now(timezone.utc).isoformat()
def save(path,value):
 path=Path(path);path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
 with path.open('w') as f:json.dump(value,f,ensure_ascii=False,sort_keys=True,indent=2)
 path.chmod(0o600)
def digest(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
 return h.hexdigest()
def schema(conn):
 result={}
 with conn.cursor() as c:
  for name,q in QUERIES.items():
   c.execute(q);result[name]=[[str(v) if v is not None else None for v in row] for row in c.fetchall()]
 return result

def schema_hash(inv):return hashlib.sha256(json.dumps(inv,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
def ident(name):return '`'+name.replace('`','``')+'`'

def parse_values(raw):
 """One-row mysqldump literal grammar: strings, NULL, numeric and --hex-blob."""
 out=[];i=0;n=len(raw);esc={48:0,110:10,114:13,90:26,92:92,39:39,34:34}
 while i<n:
  while i<n and raw[i] in b' \t':i+=1
  if raw[i:i+8].lower()==b'_binary ':i+=8
  if i<n and raw[i]==39:
   i+=1;value=bytearray();closed=False
   while i<n:
    b=raw[i];i+=1
    if b==92:
     if i>=n:raise BackupError('Truncated SQL escape')
     value.append(esc.get(raw[i],raw[i]));i+=1
    elif b==39:
     if i<n and raw[i]==39:value.append(39);i+=1
     else:closed=True;break
    else:value.append(b)
   if not closed:raise BackupError('Truncated SQL string')
   out.append(bytes(value))
  else:
   j=raw.find(b',',i);j=n if j<0 else j;token=raw[i:j].strip();i=j
   if token.upper()==b'NULL':out.append(None)
   elif token.lower().startswith(b'0x'):out.append(bytes.fromhex(token[2:].decode('ascii')))
   elif re.fullmatch(rb'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?',token):out.append(token)
   else:raise BackupError('Unsupported dump SQL literal; restore validation must not claim success')
  while i<n and raw[i] in b' \t':i+=1
  if i<n:
   if raw[i]!=44:raise BackupError('Unexpected SQL tuple separator')
   i+=1
 return out

def cell(value,datatype):
 if value is None:return b'N'
 if datatype in NUMERIC:
  text=value.decode('ascii') if isinstance(value,bytes) else str(value)
  d=decimal.Decimal(text)
  if not d.is_finite():raise BackupError('Nonfinite numeric value')
  if d==0:d=decimal.Decimal(0)
  with decimal.localcontext() as ctx:
   ctx.prec=max(100,len(d.as_tuple().digits)+abs(d.as_tuple().exponent)+10)
   return b'D'+format(d.normalize(),'f').encode('ascii')
 if isinstance(value,bytes):return b'V'+value
 return b'V'+str(value).encode('utf-8')
def row_digest(values,columns,types):
 h=hashlib.sha256()
 if len(values)!=len(columns):raise BackupError('Dump column/value count mismatch')
 for value,name in zip(values,columns):
  encoded=cell(value,types[name]);h.update(len(encoded).to_bytes(8,'big'));h.update(encoded)
 return int.from_bytes(h.digest(),'big')
def add(metrics,value):
 metrics['rows']+=1;metrics['sum']=(metrics['sum']+value)%MOD;metrics['xor']^=value

def read_config():
 values={}
 for line in (PROJECT/'.env').read_text().splitlines():
  line=line.strip()
  if not line or line.startswith('#') or '=' not in line:continue
  k,v=line.split('=',1);k=k.strip()
  if k.startswith('MYSQL_') or k=='EVA_MYSQL_DSN':values[k]=v.strip().strip('"').strip("'")
 dsn=values.get('MYSQL_DSN') or values.get('EVA_MYSQL_DSN')
 if dsn:
  p=urlparse(dsn);cfg=dict(host=p.hostname,port=p.port or 3306,user=unquote(p.username or ''),password=unquote(p.password or ''),database=p.path.lstrip('/'))
 else:cfg=dict(host=values['MYSQL_HOST'],port=int(values.get('MYSQL_PORT','3306')),user=values['MYSQL_USER'],password=values.get('MYSQL_PASSWORD',''),database=values['MYSQL_DATABASE'])
 if cfg['host'] not in ('172.16.42.102','127.0.0.1','localhost') or cfg['port']!=3306 or cfg['database']!='tool_platform':raise BackupError('Production endpoint is not explicitly authorized')
 return cfg

def option_file(path,values):
 def quote(v):return '"'+str(v).replace('\\','\\\\').replace('"','\\"').replace('\n','\\n').replace('\r','\\r')+'"'
 path.write_text('[client]\n'+''.join(k+'='+quote(v)+'\n' for k,v in values.items()))
 path.chmod(0o600)


def run(authorized=False):
 if not authorized:raise BackupError('Explicit production data backup/restore authorization required')
 os.umask(0o077)
 import pymysql
 from pymysql.constants import FIELD_TYPE
 cfg=read_config()
 for p in (PRIVATE,*PRIVATE.parents):
  if p.is_symlink():raise BackupError('Private backup directory must not contain symlinks')
 PRIVATE.mkdir(mode=0o700,exist_ok=True);PRIVATE.chmod(0o700)
 work=PRIVATE/('tool_platform-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+secrets.token_hex(3))
 work.mkdir(mode=0o700)
 public={'scope':'Authorized online tool_platform backup and private isolated restore on Mac mini only',
         'administrator':'段传成','started_at':stamp(),'work':str(work),'production_endpoint':'172.16.42.102:3306',
         'production_writes':0,'production_service_signals':0,'payload_uploaded':False,'backup_completed':False,'restore_passed':False,'test_mysql_stopped':False}
 def status(phase):save(work/'public-status.json',dict(public,phase=phase));print(json.dumps({'phase':phase,'work':str(work)},ensure_ascii=False),flush=True)
 status('preflight')
 conn=pymysql.connect(**cfg,connect_timeout=5,read_timeout=20,write_timeout=20,charset='utf8mb4')
 try:
  with conn.cursor() as cur:
   cur.execute('START TRANSACTION READ ONLY')
   cur.execute('SELECT @@version,@@datadir,@@port');version,production_dir,port=cur.fetchone()
   inv=schema(conn)
   cur.execute("SELECT TABLE_NAME,ENGINE,COALESCE(DATA_LENGTH,0)+COALESCE(INDEX_LENGTH,0) FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME")
   tablemeta=cur.fetchall()
   cur.execute('SELECT TABLE_NAME,COLUMN_NAME,DATA_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,ORDINAL_POSITION')
   types=collections.defaultdict(dict)
   for table,name,typ in cur.fetchall():types[table][name]=typ
   cur.execute('ROLLBACK')
 finally:conn.close()
 estimated=sum(int(r[2]) for r in tablemeta);free=shutil.disk_usage(PRIVATE).free;required=estimated*10+3*1024**3;reserve=20*1024**3
 public.update(production_version=version,schema_sha256=schema_hash(inv),estimated_bytes=estimated,initial_free_bytes=free,required_bytes=required,reserve_bytes=reserve,base_tables=len(tablemeta),views=sum(r[1]=='VIEW' for r in inv['tables']))
 if version.split('-')[0]!='26.7.0' or public['schema_sha256']!=EXPECTED_SCHEMA:raise BackupError('Production version/schema changed; current proof cannot authorize this snapshot')
 if any(r[1]!='InnoDB' for r in tablemeta):raise BackupError('Nontransactional table: cannot use this online backup policy')
 if free<=required+reserve:raise BackupError('Insufficient safe disk space; no backup started')
 with socket.socket() as s:s.bind(('127.0.0.1',13306))
 save(work/'production-inventory.private.json',inv)
 save(work/'preflight.private.json',dict(public,engines=list({r[1] for r in tablemeta})))
 expected={r[0]:{'rows':0,'sum':0,'xor':0,'columns':[]} for r in tablemeta}
 credentials=work/'production-client.temporary.cnf'
 option_file(credentials,dict(host=cfg['host'],port=cfg['port'],user=cfg['user'],password=cfg['password'],protocol='TCP',default_character_set='utf8mb4'))
 # Use valid option spelling; default_character_set is an accepted MySQL underscore alias.
 archive_partial=work/'tool_platform.sql.gz.partial';archive=work/'tool_platform.sql.gz'
 args=[str(DUMP),'--defaults-file='+str(credentials),'--no-login-paths','--single-transaction','--skip-lock-tables','--quick','--routines','--events','--triggers','--hex-blob','--set-gtid-purged=OFF','--no-tablespaces','--complete-insert','--skip-extended-insert','--skip-add-locks','--tz-utc','--default-character-set=utf8mb4','--column-statistics=0','--databases','tool_platform']
 status('online_consistent_dump')
 dump=None;last=b'';raw_bytes=0;raw_hash=hashlib.sha256();tables_seen=set()
 try:
  with (work/'mysqldump.stderr.private.log').open('wb') as error, gzip.open(archive_partial,'xb',compresslevel=6) as out:
   dump=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=error,stdin=subprocess.DEVNULL)
   for line in dump.stdout:
    out.write(line);raw_hash.update(line);raw_bytes+=len(line);last=line
    if line.startswith(b'CREATE TABLE `'):
     match=re.match(rb'CREATE TABLE `([A-Za-z0-9_]+)`',line)
     if match:tables_seen.add(match.group(1).decode('ascii'))
    if line.startswith(b'INSERT INTO '):
     match=INSERT.match(line.rstrip(b'\r\n'))
     if not match:raise BackupError('Unsupported INSERT format in backup')
     table=match[1].decode('ascii')
     if table not in expected:raise BackupError('Dump contains an unexpected business table')
     columns=[x.decode('ascii') for x in re.findall(rb'`([A-Za-z0-9_]+)`',match[2])]
     if expected[table]['columns'] and expected[table]['columns']!=columns:raise BackupError('Dump INSERT column list changed')
     expected[table]['columns']=columns
     add(expected[table],row_digest(parse_values(match[3]),columns,types[table]))
    if raw_bytes%(16*1024*1024)<len(line) and shutil.disk_usage(PRIVATE).free<reserve:raise BackupError('Disk reserve reached; aborting only our backup reader')
   dump.stdout.close();code=dump.wait(timeout=30)
  if code!=0:raise BackupError('mysqldump failed; private error log retained, no production permissions changed')
  if not last.startswith(b'-- Dump completed on '):raise BackupError('Backup completion marker missing')
  if tables_seen!=set(expected):raise BackupError('Backup CREATE TABLE coverage incomplete')
  os.replace(archive_partial,archive);archive.chmod(0o600)
 finally:
  credentials.unlink(missing_ok=True)
  if dump is not None and dump.poll() is None:dump.terminate();dump.wait(timeout=30)
 public.update(backup_completed=True,backup_path=str(archive),backup_sha256=digest(archive),compressed_bytes=archive.stat().st_size,uncompressed_bytes=raw_bytes,backup_completed_at=stamp())
 # Re-read the entire compressed file (gzip CRC/end-of-stream) and match SQL stream hash.
 check=hashlib.sha256()
 with gzip.open(archive,'rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''):check.update(block)
 if check.hexdigest()!=raw_hash.hexdigest():raise BackupError('Backup compression integrity mismatch')
 public['gzip_integrity_passed']=True
 save(work/'backup-row-manifest.private.json',expected)
 status('backup_validated_starting_isolated_restore')
 restore=work/'restore-validation';restore.mkdir(mode=0o700);datadir=restore/'mysql';datadir.mkdir(mode=0o700)
 if datadir.resolve()==Path(production_dir).resolve():raise BackupError('Restore path matches production data directory')
 sockdir=Path(tempfile.mkdtemp(prefix='eva-private-restore-'));sockdir.chmod(0o700);sock=sockdir/'test.sock'
 basedir=BINARY.resolve().parent.parent;server=None;root_conn=None;restore_options=restore/'restore-client.temporary.cnf'
 try:
  with (restore/'mysqld.private.log').open('wb') as log:
   init=subprocess.run([str(BINARY),'--no-defaults','--initialize-insecure','--basedir='+str(basedir),'--datadir='+str(datadir),'--log-error='+str(restore/'mysql-error.private.log')],stdout=log,stderr=subprocess.STDOUT,timeout=120)
  if init.returncode:raise BackupError('Private restore MySQL initialization failed')
  command=[str(BINARY),'--no-defaults','--basedir='+str(basedir),'--datadir='+str(datadir),'--port=13306','--skip-networking','--mysqlx=0','--socket='+str(sock),'--pid-file='+str(restore/'mysql.pid'),'--log-error='+str(restore/'mysql-error.private.log'),'--event-scheduler=OFF','--skip-log-bin','--local-infile=0','--secure-file-priv=NULL','--innodb-buffer-pool-size=64M','--innodb-redo-log-capacity=64M']
  with (restore/'mysqld.private.log').open('ab') as log:server=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  deadline=time.monotonic()+45
  while time.monotonic()<deadline:
   if server.poll() is not None:break
   try:root_conn=pymysql.connect(unix_socket=str(sock),user='root',password='',connect_timeout=1,autocommit=True,charset='utf8mb4');break
   except Exception:time.sleep(.2)
  if root_conn is None:raise BackupError('Private restore instance failed to start')
  with root_conn.cursor() as cur:
   cur.execute('SELECT @@version,@@datadir,@@port,@@skip_networking,@@event_scheduler,@@server_uuid');rv,rd,rp,no_network,event_state,uuid=cur.fetchone()
   if rv.split('-')[0]!=version.split('-')[0] or Path(rd).resolve()!=datadir.resolve() or int(rp) not in (0,13306) or not no_network or event_state!='OFF':raise BackupError('Restore identity/network/scheduler safety mismatch')
   password=secrets.token_urlsafe(32);cur.execute('ALTER USER %s@%s IDENTIFIED BY %s',('root','localhost',password))
  root_conn.close();root_conn=None
  option_file(restore_options,dict(user='root',password=password,socket=str(sock),protocol='SOCKET',default_character_set='utf8mb4'))
  with (restore/'mysql-restore.stderr.private.log').open('wb') as log,gzip.open(archive,'rb') as src:
   child=subprocess.Popen([str(MYSQL),'--defaults-file='+str(restore_options),'--no-login-paths','--binary-mode','--max-allowed-packet=256M'],stdin=subprocess.PIPE,stdout=log,stderr=log)
   try:
    for block in iter(lambda:src.read(1024*1024),b''):child.stdin.write(block)
    child.stdin.close();code=child.wait(timeout=300)
   finally:
    if child.poll() is None:child.terminate();child.wait(timeout=30)
  if code:raise BackupError('Isolated restore SQL failed; no production restore attempted')
  # Raw text conversions avoid Python float/date rounding relative to dump values.
  conv=pymysql.converters.conversions.copy()
  for typ in list(conv):
   if isinstance(typ,int):conv[typ]=lambda value:value
  root_conn=pymysql.connect(unix_socket=str(sock),user='root',password=password,database='tool_platform',autocommit=True,charset='utf8mb4',conv=conv)
  restored=schema(root_conn)
  if restored!=inv:raise BackupError('Restored full original structural inventory differs')
  actual={}
  for table,record in expected.items():
   columns=record['columns']
   if not columns:
    with root_conn.cursor() as cur:cur.execute('SELECT COUNT(*) FROM '+ident(table));count=int(cur.fetchone()[0])
    if count:raise BackupError('An expected empty table is nonempty after restore')
    actual[table]=dict(record);continue
   metric={'rows':0,'sum':0,'xor':0,'columns':columns}
   with root_conn.cursor(pymysql.cursors.SSCursor) as cur:
    cur.execute('SELECT '+','.join(ident(n) for n in columns)+' FROM '+ident(table))
    for row in cur:add(metric,row_digest(row,columns,types[table]))
   if metric!=record:raise BackupError('Restored table count/content hash does not match actual dump snapshot: '+table)
   actual[table]=metric
  save(restore/'restored-row-manifest.private.json',actual)
  # Preserve original view definitions. Only dummy locked definers are created in TEST.
  with root_conn.cursor() as cur:
   cur.execute('SELECT TABLE_NAME,DEFINER FROM information_schema.VIEWS WHERE TABLE_SCHEMA=DATABASE()');views=cur.fetchall()
   for view,definer in views:
    user,host=definer.rsplit('@',1)
    cur.execute('SELECT COUNT(*) FROM mysql.user WHERE User=%s AND Host=%s',(user,host))
    if int(cur.fetchone()[0])==0:
     cur.execute('CREATE USER %s@%s IDENTIFIED BY %s ACCOUNT LOCK',(user,host,secrets.token_urlsafe(32)))
     cur.execute('GRANT SELECT ON `tool_platform`.* TO %s@%s',(user,host))
    cur.execute('SELECT COUNT(*) FROM '+ident(view));cur.fetchone()
  public.update(restore_passed=True,restored_schema_sha256=schema_hash(restored),all_base_table_counts_and_content_hashes_match=True,base_tables_checked=len(actual),views_readable=len(views),restore_version=rv,restore_requested_port=13306,restore_effective_port=int(rp),restore_network='private Unix socket only; TCP disabled',restore_event_scheduler=event_state,restore_datadir=str(datadir),restore_pid=server.pid,restore_server_uuid=uuid,restore_completed_at=stamp())
 finally:
  restore_options.unlink(missing_ok=True)
  if root_conn is not None:root_conn.close()
  if server is not None and server.poll() is None:
   server.terminate()
   try:server.wait(timeout=30)
   except subprocess.TimeoutExpired:raise BackupError('Owned restore MySQL did not stop normally; no KILL used')
  public['test_mysql_stopped']=server is not None and server.poll() is not None
  if sockdir.exists():shutil.rmtree(sockdir)
  save(work/'public-status.json',public)
 if not public['test_mysql_stopped']:raise BackupError('Restore cleanup incomplete')
 # Check the production schema once more using SELECT only; never modify server flags.
 conn=pymysql.connect(**cfg,connect_timeout=5,read_timeout=20,write_timeout=20)
 try:
  with conn.cursor() as cur:cur.execute('START TRANSACTION READ ONLY')
  final_inv=schema(conn)
  with conn.cursor() as cur:cur.execute('ROLLBACK')
 finally:conn.close()
 if final_inv!=inv:raise BackupError('Production structural drift during backup/restore validation')
 public.update(production_schema_still_matches=True,finished_at=stamp(),backup_mode='mysqldump single-transaction, quick, no production table locks; one INSERT per row for independent snapshot row/content validation',row_validation='All 50 base tables: backup INSERT tuple count plus order-independent SHA256 row content aggregate, compared to actual restored rows; no sensitive digests exported',permissions='private directories700, files600',critical_tables_checked=['users','roles','permissions','user_roles','role_permissions','user_permission_overrides','auth_identity_links','xc_settings','xc_jobs','vr_settings','vr_jobs'],production_processes=subprocess.run(['ps','-p','1824,18802,75139,75159','-o','pid=,lstart=,comm='],capture_output=True,text=True).stdout)
 for p in work.rglob('*'):
  if p.is_file():p.chmod(0o600)
  elif p.is_dir():p.chmod(0o700)
 save(work/'backup-restore-public.json',public);status('complete')
 print(json.dumps(public,ensure_ascii=False),flush=True)
 return public

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--authorized-production-backup-and-isolated-restore',action='store_true');a=p.parse_args()
 try:run(a.authorized_production_backup_and_isolated_restore)
 except BackupError as exc:print(json.dumps({'failed':True,'safe_reason':str(exc)},ensure_ascii=False),flush=True);raise SystemExit(1)
 except Exception as exc:print(json.dumps({'failed':True,'exception_type':type(exc).__name__,'safe_reason':'Unexpected validation failure; sensitive values suppressed. Do not claim backup/restore passed.'}),flush=True);raise SystemExit(1)
