import json,re,hashlib,zlib,base64,socket
from pathlib import Path
from urllib.parse import urlparse,unquote
import pymysql
ROOT=Path('/Volumes/1T移动硬盘/Project0901/EvaDance')
assert socket.gethostname()=='AppledeMac-mini.local'
v={}
for line in (ROOT/'.env').read_text().splitlines():
 if '=' in line and not line.lstrip().startswith('#'):
  k,s=line.split('=',1);v[k.strip()]=s.strip().strip('"').strip("'")
dsn=v.get('MYSQL_DSN') or v.get('EVA_MYSQL_DSN')
if dsn:
 p=urlparse(dsn);cfg=dict(host=p.hostname,port=p.port or 3306,user=unquote(p.username or ''),password=unquote(p.password or ''),database=p.path.lstrip('/'))
else:cfg=dict(host=v['MYSQL_HOST'],port=int(v.get('MYSQL_PORT','3306')),user=v['MYSQL_USER'],password=v.get('MYSQL_PASSWORD',''),database=v['MYSQL_DATABASE'])
assert cfg['host'] in ('172.16.42.102','127.0.0.1','localhost') and cfg['port']==3306 and cfg['database']=='tool_platform'
QUERIES=json.loads("{\"columns\":\"SELECT TABLE_NAME,COLUMN_NAME,COLUMN_TYPE,IS_NULLABLE,COLUMN_DEFAULT,EXTRA,CHARACTER_SET_NAME,COLLATION_NAME,GENERATION_EXPRESSION FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,ORDINAL_POSITION\",\"tables\":\"SELECT TABLE_NAME,TABLE_TYPE,ENGINE,TABLE_COLLATION FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME\",\"indexes\":\"SELECT TABLE_NAME,INDEX_NAME,NON_UNIQUE,SEQ_IN_INDEX,COLUMN_NAME,SUB_PART,INDEX_TYPE FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME,INDEX_NAME,SEQ_IN_INDEX\",\"foreign_keys\":\"SELECT k.TABLE_NAME,k.CONSTRAINT_NAME,k.COLUMN_NAME,k.REFERENCED_TABLE_NAME,k.REFERENCED_COLUMN_NAME,r.UPDATE_RULE,r.DELETE_RULE FROM information_schema.KEY_COLUMN_USAGE k JOIN information_schema.REFERENTIAL_CONSTRAINTS r ON k.CONSTRAINT_SCHEMA=r.CONSTRAINT_SCHEMA AND k.CONSTRAINT_NAME=r.CONSTRAINT_NAME AND k.TABLE_NAME=r.TABLE_NAME WHERE k.TABLE_SCHEMA=DATABASE() ORDER BY k.TABLE_NAME,k.CONSTRAINT_NAME,k.ORDINAL_POSITION\"}")
audit=[];conn=None
try:
 conn=pymysql.connect(**cfg,connect_timeout=5,read_timeout=15,write_timeout=5,autocommit=True,local_infile=False)
 with conn.cursor() as c:
  c.execute('START TRANSACTION READ ONLY');audit.append('START TRANSACTION READ ONLY')
  def fetch(q):
   assert q.startswith(('SELECT ','SHOW CREATE TABLE ','SHOW CREATE VIEW '))
   c.execute(q);audit.append(q)
   return [[str(x) if x is not None else None for x in row] for row in c.fetchall()]
  version=fetch('SELECT VERSION(),@@version_comment,@@version_compile_os,@@version_compile_machine,@@character_set_server,@@collation_server,@@sql_mode,@@lower_case_table_names,@@transaction_isolation,@@system_time_zone,@@port,DATABASE()')[0]
  inv={k:fetch(q) for k,q in QUERIES.items()}
  creates={}
  for name,kind,*_ in inv['tables']:
   assert re.fullmatch(r'[A-Za-z0-9_]+',name)
   creates[name]=fetch(('SHOW CREATE VIEW ' if kind=='VIEW' else 'SHOW CREATE TABLE ')+'\x60'+name+'\x60')[0][1]
  extra={'checks':fetch('SELECT tc.TABLE_NAME,tc.CONSTRAINT_NAME,cc.CHECK_CLAUSE FROM information_schema.TABLE_CONSTRAINTS tc JOIN information_schema.CHECK_CONSTRAINTS cc ON tc.CONSTRAINT_SCHEMA=cc.CONSTRAINT_SCHEMA AND tc.CONSTRAINT_NAME=cc.CONSTRAINT_NAME WHERE tc.TABLE_SCHEMA=DATABASE() ORDER BY tc.TABLE_NAME,tc.CONSTRAINT_NAME'),'triggers':fetch('SELECT TRIGGER_NAME,EVENT_MANIPULATION,EVENT_OBJECT_TABLE,ACTION_TIMING FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() ORDER BY TRIGGER_NAME')}
  second={k:fetch(q) for k,q in QUERIES.items()}
  digest=hashlib.sha256(json.dumps(inv,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
  result={'inventory':inv,'create':creates,'extra':extra,'version':version,'schema_sha256':digest,'snapshot_stable':inv==second,'query_audit':audit,'device_id':'3d12d22c-d61a-4d5c-bffd-46c6d587a036','hostname':socket.gethostname(),'project':str(ROOT),'endpoint':str(cfg['host'])+':3306','database':cfg['database'],'read_only_transaction':True,'business_queries':0,'persistent_writes':0}
 conn.rollback();audit.append('ROLLBACK')
 print('EVA_METADATA_ZLIB:'+base64.b64encode(zlib.compress(json.dumps(result,ensure_ascii=False).encode())).decode())
except Exception as e:
 print(json.dumps({'error_type':type(e).__name__,'mysql_code':e.args[0] if e.args and isinstance(e.args[0],int) else None}))
finally:
 if conn:conn.close()
