"""TEST ONLY: explicitly loopback-pinned HTTPS broker / two separate client processes.

Not a production launcher. Config must bind a synthetic DB on 127.0.0.1 on the approved non-production test port.
"""
import argparse,json,os,socket
from pathlib import Path

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',required=True);args=p.parse_args()
    path=Path(args.config)
    if path.stat().st_mode & 0o077:raise RuntimeError('private test config required')
    cfg=json.loads(path.read_text())
    approved_port = int(os.getenv('EVA_XMP_TEST_MYSQL_PORT','13306'))
    if approved_port in (3306,33060) or not (1024 < approved_port < 65535):
        raise RuntimeError('unsafe synthetic database test port')
    if cfg['mysql']['host']!='127.0.0.1' or cfg['mysql']['port']!=approved_port or not cfg['mysql']['database'].startswith('eva_acceptance_'):raise RuntimeError('not a pinned synthetic database')
    os.environ.update({k:str(v) for k,v in cfg['env'].items()})
    import project_env
    project_env.load_dotenv=lambda *a,**kw:None
    import pymysql
    from pymysql.cursors import DictCursor
    from backend import db
    from backend.plugins.tools_xmp_creative import sync_lease,broker_policy as policy
    def connect(values):
        conn=pymysql.connect(**values,autocommit=False,cursorclass=DictCursor)
        with conn.cursor() as cur:
            cur.execute('SELECT @@server_uuid AS uuid,@@port AS port,@@datadir AS directory')
            r=cur.fetchone()
            if r['uuid']!=cfg['identity']['server_uuid'] or r['port']!=approved_port or Path(r['directory']).resolve()!=Path(cfg['identity']['datadir']):conn.close();raise RuntimeError('test MySQL identity mismatch')
        return conn
    db.connect=lambda **kw:connect(cfg['mysql'])
    sync_lease.controller=lambda:sync_lease.Controller(lambda:connect(cfg['writer']))
    from backend.plugins.tools_xmp_creative.broker_app import create_app,shared_session_user
    if cfg['role']=='broker':
        from backend.plugins.tools_xmp_creative import service
        from backend.integrations.xmp_scraper.client import XmpClient
        class FakeSession:
            def post(self,url,json,**kw):
                document=__import__('json').loads(Path(cfg['records']).read_text())
                if url.endswith('/material/list'):
                    ids={str(x) for x in json.get('user_material_id',[])}
                    rows=[r for r in document['items'] if not ids or str(r['user_material_id']) in ids]
                else:
                    ids={str(x) for x in json.get('parent_folder_id',[])}
                    rows=[r for r in document['folders'] if not ids or str(r['folder_id']) in ids]
                from types import SimpleNamespace
                return SimpleNamespace(status_code=200,json=lambda:{'code':0,'data':rows})
        def client(**kw):
            policy.require_owner()
            c=XmpClient(client_id='TEST-client',client_secret='TEST-secret',base_url='https://mock.invalid',**kw)
            c._session=FakeSession();return c
        service._make_client=client
        app=create_app(start_scheduler=False)
    else:
        from fastapi import FastAPI,Request,HTTPException
        from starlette.concurrency import run_in_threadpool
        from fastapi.responses import JSONResponse
        from backend.auth.service import SESSION_COOKIE
        from backend.plugins.tools_xmp_creative.materials import check_user,request_query
        from backend.plugins.tools_xmp_creative.routes import MaterialResolve,MaterialUrls
        app=FastAPI()
        @app.middleware('http')
        async def auth(req,call_next):
            if req.url.path=='/api/health/live':return await call_next(req)
            user=await run_in_threadpool(shared_session_user,req.cookies.get(SESSION_COOKIE))
            try:check_user(user)
            except HTTPException as exc:return JSONResponse({'detail':exc.detail},status_code=exc.status_code)
            req.state.user=user;return await call_next(req)
        @app.get('/api/health/live')
        def health():return {'alive':True}
        @app.post('/api/tools/xmp-creative/materials/resolve')
        def resolve(body:MaterialResolve,req:Request):return request_query(req,body.local_ids,force=body.force)
        @app.post('/api/tools/xmp-creative/materials/lookup-url')
        def lookup(body:MaterialUrls,req:Request):return request_query(req,body.urls,urls=True)
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=cfg['port'],access_log=False,log_level='warning',
                ssl_certfile=cfg.get('cert'),ssl_keyfile=cfg.get('key'))

if __name__=='__main__':main()
