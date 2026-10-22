"""Credential-scoped local metadata index; official API and folder ACL remain authoritative.

SQLite is private client metadata, never a shared-MySQL migration. Old unscoped
artifacts cannot be silently adopted into another company's credential namespace.
"""
from __future__ import annotations
import hashlib,json,os,re,sqlite3,time
from pathlib import Path
from fastapi import HTTPException
from backend.integrations.video_review.material_identity import canonical_url,asset_key
from backend.integrations.xmp_scraper.client import XmpApiError

URL_TTL=60
ERROR_MESSAGES={
    'rate_limited':'XMP请求限流，请稍后重新查询；尚未提交审核',
    'permission_denied':'公司XMP API账号没有查询权限，请管理员检查授权',
    'permission_check_unavailable':'无法核实文件夹授权，暂不返回企业素材',
    'api_unavailable':'XMP查询服务暂不可用，旧索引保留但过期链接不用于审核',
    'not_found_or_forbidden':'未找到素材或无目录权限，请检查Local ID及企业目录授权',
}

def check_user(user):
    if not user or user.get('id') is None:raise HTTPException(401,'请登录EVA后查询XMP素材，免登录审核不授予企业素材权限')
    if 'tools.xmp-creative' not in user.get('permissions',[]):raise HTTPException(403,'没有XMP创意视频权限')

def manager(user):
    from backend.services.module_settings import can_manage_shared_config
    return can_manage_shared_config(user)

def client_scope(client):
    return hashlib.sha256((client.base_url+'\0'+client.client_id).encode()).hexdigest()

class Index:
    def __init__(self,root):
        self.path=Path(root)/'metadata.sqlite3';self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700);self.path.parent.chmod(0o700)
        with self.db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS materials(scope TEXT,local_id TEXT,payload TEXT,fetched REAL,PRIMARY KEY(scope,local_id))')
            c.execute('CREATE TABLE IF NOT EXISTS folder_acl(scope TEXT,folder_id TEXT,payload TEXT,fetched REAL,PRIMARY KEY(scope,folder_id))')
            c.execute('CREATE TABLE IF NOT EXISTS imported(scope TEXT,path TEXT,mtime REAL,PRIMARY KEY(scope,path))')
        self.path.chmod(0o600)
    def db(self):return sqlite3.connect(self.path,timeout=10)
    def get(self,scope,ids):
        with self.db() as c:
            return {lid:(json.loads(payload),stamp) for lid,payload,stamp in c.execute('SELECT local_id,payload,fetched FROM materials WHERE scope=? AND local_id IN ('+','.join('?' for _ in ids)+')',[scope,*ids])}
    def put(self,scope,items,stamp=None):
        stamp=time.time() if stamp is None else stamp
        with self.db() as c:
            for r in items:
                lid=r.get('user_material_id',r.get('local_id'))
                if lid is None:continue
                previous=c.execute('SELECT payload FROM materials WHERE scope=? AND local_id=?',(scope,str(lid))).fetchone()
                if previous and str(json.loads(previous[0]).get('updated_time') or '')>str(r.get('updated_time') or ''):continue
                c.execute('INSERT INTO materials VALUES(?,?,?,?) ON CONFLICT(scope,local_id) DO UPDATE SET payload=excluded.payload,fetched=excluded.fetched WHERE excluded.fetched>=materials.fetched',(scope,str(lid),json.dumps(r,ensure_ascii=False),stamp))
    def import_sync(self,scope):
        for path in sorted(self.path.parent.glob('*/materials_*.json')):
            if path.is_symlink() or path.stat().st_size>32*1024**2:continue
            stamp=path.stat().st_mtime
            with self.db() as c:done=c.execute('SELECT mtime FROM imported WHERE scope=? AND path=?',(scope,str(path))).fetchone()
            if done and done[0]==stamp:continue
            try:doc=json.loads(path.read_text())
            except (ValueError,OSError):continue
            if doc.get('credential_scope')!=scope or doc.get('complete') is not True:continue
            try:
                receipt_path=path.with_suffix(path.suffix+'.receipt.json')
                if receipt_path.is_symlink():continue
                receipt=json.loads(receipt_path.read_text())
                from .broker_policy import node,host
                csv_path=path.with_suffix('.csv')
                if receipt.get('source_node_id')!=node() or receipt.get('source_host')!=host() or receipt.get('credential_scope')!=scope:continue
                if receipt.get('json_sha256')!=hashlib.sha256(path.read_bytes()).hexdigest() or csv_path.is_symlink() or receipt.get('csv_sha256')!=hashlib.sha256(csv_path.read_bytes()).hexdigest():continue
            except (OSError,ValueError,RuntimeError):continue
            self.put(scope,doc.get('items',[]),stamp)
            with self.db() as c:c.execute('INSERT OR REPLACE INTO imported VALUES(?,?,?)',(scope,str(path),stamp))
    def folders(self,scope,ids,client,force=False):
        now=time.time();found={}
        with self.db() as c:
            for fid,payload,stamp in c.execute('SELECT folder_id,payload,fetched FROM folder_acl WHERE scope=?',[scope]):
                if fid in ids and not force and 0<=now-stamp<URL_TTL:found[fid]=json.loads(payload)
        missing=[int(fid) for fid in ids if fid not in found and str(fid).isdigit()]
        if missing:
            rows=client.read_retry(client.list_folders,folder_type=2,parent_folder_id=missing) if hasattr(client,'read_retry') else client.list_folders(folder_type=2,parent_folder_id=missing)
            with self.db() as c:
                for r in rows:
                    fid=str(r.get('folder_id',''))
                    if fid in ids:
                        found[fid]=r;c.execute('INSERT OR REPLACE INTO folder_acl VALUES(?,?,?,?)',(scope,fid,json.dumps(r),now))
        return found

def _value(r,raw,normalized):return r.get(raw,r.get(normalized))

def public_item(r,scope,source='xmp_api'):
    url=canonical_url(_value(r,'file_url','video_url'))
    item=dict(platform='xmp',workspace_id=None,local_id=str(_value(r,'user_material_id','local_id')),
              material_id=_value(r,'material_id','id'),md5_file_id=_value(r,'md5_file_id','md5') or None,
              original_filename=_value(r,'material_name','name') or None,video_url=url,
              url_status='ready' if url else 'missing',metadata_source=source,metadata_scope=scope,
              folder_id=r.get('folder_id'),updated_time=r.get('updated_time'))
    item['asset_key']=asset_key(item)
    if not item['original_filename'] or not item['md5_file_id']:
        item['url_status']='incomplete'
        item['error']='官方元数据缺少原名或内容MD5，请重新查询；未提交审核'
    return item

def resolve(local_ids,user,*,force=False,client=None,index=None):
    check_user(user)
    ids=list(dict.fromkeys(str(x).strip() for x in local_ids))
    if not ids or len(ids)>100 or any(not re.fullmatch(r'[1-9][0-9]{0,19}',x) for x in ids):raise HTTPException(422,'Local ID需为正整数；一次最多100个')
    # Existing guarded colleague processes do not create independent company API quotas.
    if client is None:
        from .broker_policy import require_owner
        require_owner()
    if client is None:
        from .service import _make_client
        client=_make_client(timeout=25)
    if index is None:
        from backend.services.module_settings import module_data_dir
        from .broker_policy import data_root
        index=Index(data_root())
    scope=client_scope(client);index.import_sync(scope);cached=index.get(scope,ids);now=time.time();records={};sources={}
    missing=[]
    for lid in ids:
        old=cached.get(lid)
        if old and not force and 0<=now-old[1]<URL_TTL:records[lid]=old[0];sources[lid]='sync_cache'
        else:missing.append(lid)
    error=None
    if missing:
        received={};page=1;seen=set()
        try:
            while True:
                kwargs=dict(user_material_id=missing,page=page,page_size=100)
                rows=client.read_retry(client.list_materials_page,**kwargs) if hasattr(client,'read_retry') else client.list_materials_page(**kwargs)
                if not rows:break
                mark=hashlib.sha256(json.dumps(rows,sort_keys=True,default=str).encode()).hexdigest()
                if mark in seen or page>20:raise XmpApiError('素材分页异常')
                seen.add(mark)
                for row in rows:
                    lid=str(row.get('user_material_id',''))
                    if lid in missing:
                        if lid in received and received[lid]!=row:raise XmpApiError('Local ID返回冲突')
                        received[lid]=row
                if len(rows)<100:break
                page+=1
            index.put(scope,received.values(),now);records.update(received);sources.update({lid:'xmp_api' for lid in received})
        except XmpApiError as exc:
            # Keep old valid index; never call a stale URL ready after a failed refresh.
            error='rate_limited' if exc.code==429 or '频繁' in str(exc) or 'frequent' in str(exc).lower() else 'permission_denied' if exc.code in (401,403) or '权限' in str(exc) else 'api_unavailable'
    folder_ids={str(r.get('folder_id')) for r in records.values() if r.get('folder_id') is not None}
    acl={}
    if not manager(user):
        try:acl=index.folders(scope,folder_ids,client,force=force)
        except XmpApiError:error='permission_check_unavailable';records={}
    out=[]
    for lid in ids:
        r=records.get(lid);folder=acl.get(str((r or {}).get('folder_id')),{});allowed=manager(user) or (folder.get('folder_type')==2 and folder.get('auth_type')==4)
        if not r or not allowed or int(r.get('is_deleted') or 0) or r.get('material_type') != 'video':
            reason=error or 'not_found_or_forbidden'
            out.append(dict(platform='xmp',local_id=lid,workspace_id=None,material_id=None,original_filename=None,video_url=None,url_status='missing',metadata_source=None,error=reason,error_message=ERROR_MESSAGES[reason]));continue
        out.append(public_item(r,scope,sources.get(lid,'sync_cache')))
    return dict(ok=True,items=out,requested=len(ids),ready=sum(x.get('url_status')=='ready' for x in out))

def lookup_urls(urls,user,*,client=None,index=None):
    check_user(user)
    if not urls or len(urls)>100 or any(not canonical_url(u) for u in urls):raise HTTPException(422,'查询需提供HTTP视频地址，一次最多100条')
    if client is None:
        from .broker_policy import require_owner
        require_owner()
    if client is None:
        from .service import _make_client
        client=_make_client(timeout=25)
    if index is None:
        from backend.services.module_settings import module_data_dir
        from .broker_policy import data_root
        index=Index(data_root())
    scope=client_scope(client);index.import_sync(scope);all_rows=[]
    with index.db() as c:all_rows=[json.loads(p) for (p,) in c.execute('SELECT payload FROM materials WHERE scope=?',[scope])]
    result=[]
    for url in urls:
        matches=[r for r in all_rows if canonical_url(_value(r,'file_url','video_url'))==canonical_url(url)]
        ids=[str(_value(r,'user_material_id','local_id')) for r in matches]
        visible=resolve(ids,user,client=client,index=index)['items'] if ids else []
        visible=[r for r in visible if r.get('url_status')=='ready']
        if len(visible)==1:result.append(dict(visible[0],requested_url=url))
        else:result.append(dict(requested_url=url,video_url=url,local_id=None,original_filename=None,url_status='ambiguous' if len(visible)>1 else 'unresolved',error='请补充Local ID，不能从CDN哈希猜原名'))
    return dict(ok=True,items=result)

def validate_submission(raw,user,resolver=None):
    records=[dict(x) for x in raw or []]
    xmp=[r for r in records if r.get('platform')=='xmp']
    if not xmp:return []
    if len(xmp)>100:raise HTTPException(422,'每次最多100个XMP素材')
    response=(resolver or resolve)([r.get('local_id') for r in xmp],user,force=True)
    real={r['local_id']:r for r in response['items']};out=[];seen=set()
    for old in xmp:
        if not all(old.get(k) for k in ('metadata_scope','md5_file_id','original_filename')):raise HTTPException(409,'请先完成素材身份预览，不允许仅凭Local ID直接付费审核')
        current=real.get(str(old.get('local_id')),{})
        if current.get('url_status')!='ready' or not current.get('original_filename'):raise HTTPException(409,'XMP素材未能关联，请刷新预览或检查权限')
        for key in ('material_id','md5_file_id','original_filename','metadata_scope'):
            if old.get(key) is not None and str(old[key])!=str(current.get(key)):raise HTTPException(409,'素材身份/名称已更新，请重新预览后确认')
        if current['asset_key'] not in seen:out.append(current);seen.add(current['asset_key'])
    urls={}
    for r in out:
        if r['video_url'] in urls and urls[r['video_url']]!=r.get('md5_file_id'):raise HTTPException(409,'同一URL的内容身份冲突，请重新同步')
        urls[r['video_url']]=r.get('md5_file_id')
    return out

def request_query(request,ids,*,force=False,urls=False):
    check_user(getattr(request.state,'user',None))
    from .broker_policy import mode,check_origin,broker_url,require_owner,data_root
    check_origin(request.headers.get('origin'))
    broker=os.getenv('XMP_METADATA_BROKER_URL','').strip().rstrip('/')
    if mode()=='disabled':raise HTTPException(503,'XMP素材服务角色尚未配置；不会调用公司API')
    if mode()=='broker' and broker:raise HTTPException(503,'Broker主机不能再配置上游Broker，禁止循环代理')
    if broker:
        broker,verify=broker_url()
        if request.headers.get('x-eva-xmp-broker-hop'):raise HTTPException(503,'统一素材查询地址形成循环')
        from backend.auth.service import SESSION_COOKIE
        from backend.integrations.direct_session import direct_session
        token=request.cookies.get(SESSION_COOKIE)
        if not token:raise HTTPException(401,'请先登录EVA，企业素材查询不支持免登录')
        path='/materials/lookup-url' if urls else '/materials/resolve'
        body={'urls':ids} if urls else {'local_ids':ids,'force':force}
        try:
            response=direct_session().post(broker+'/api/tools/xmp-creative'+path,json=body,cookies={SESSION_COOKIE:token},headers={'X-EVA-XMP-Broker-Hop':'1','Origin':request.headers.get('origin','')},timeout=(5,45),allow_redirects=False,verify=verify)
            if response.status_code in (401,403):raise HTTPException(response.status_code,'统一素材查询服务拒绝访问，请检查账号或XMP目录权限')
            if response.status_code!=200:raise HTTPException(503,'统一素材查询服务暂不可用')
            result=response.json()
            if not isinstance(result,dict) or not isinstance(result.get('items'),list):raise HTTPException(503,'统一素材查询返回无效')
            return result
        except HTTPException:raise
        except Exception as exc:raise HTTPException(503,'无法连接统一素材查询服务；未调用审核模型') from exc
    require_owner()
    return lookup_urls(ids,request.state.user) if urls else resolve(ids,request.state.user,force=force)
