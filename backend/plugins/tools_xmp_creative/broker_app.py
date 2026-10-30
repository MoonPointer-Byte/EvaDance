"""Standalone metadata service: no native app imports, migrations or permission seeding.

Run with uvicorn ...broker_app:create_app --factory, behind a trusted TLS proxy.
The existing EVA session/role/override schema is read, never initialized here.
"""
from contextlib import asynccontextmanager
import hashlib
import os
from fastapi import FastAPI,HTTPException,Request
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from . import broker_policy as policy
from .materials import request_query,check_user,manager,Index
from .routes import MaterialResolve,MaterialUrls,CrawlRequest


def shared_session_user(token):
    if not token or token.startswith('eva-local-dev-'):return None
    from backend.db import db_conn
    from backend.auth.service import public_user
    from tools.eva_updater.client_runtime import client_permissions
    with db_conn() as conn:
        with conn.cursor() as cur:
            # Explicit projection excludes password_hash and all credential data.
            cur.execute("SELECT u.id,u.username,u.display_name,u.email,u.avatar_text,u.status,u.access_level FROM auth_sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=%s AND s.revoked_at IS NULL AND s.expires_at>NOW(3) AND u.status=1 AND u.deleted_at IS NULL",(hashlib.sha256(token.encode()).hexdigest(),))
            row=cur.fetchone()
            if not row:return None
            user=public_user(cur,row)
            projected=client_permissions(user['roles'],user['permissions'])
            # Legacy broad-access and admin aliases must not regrant an explicit deny.
            cur.execute("SELECT p.code FROM user_permission_overrides d JOIN permissions p ON p.id=d.permission_id WHERE d.user_id=%s AND d.effect='deny' AND (d.expires_at IS NULL OR d.expires_at>NOW(3))",(user['id'],))
            denied={r['code'] for r in cur.fetchall()}
            user['permissions']=[code for code in projected if code not in denied]
            user['is_admin']='eva.account.manage' in user['permissions']
            user['capabilities']=user['permissions']
            return user


def gate_ready():
    policy.require_owner()
    from .sync_lease import controller
    owner=controller().check_owner(policy.node(),policy.host())
    # Only administrator may set gate_revision; service role cannot alter this column.
    if not owner['enabled'] or owner['gate_revision']!=1:
        raise RuntimeError('XMP同步控制未启用或旧写入门禁未经管理员验收')
    index=Index(policy.data_root())
    with index.db() as cur:
        if cur.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise RuntimeError('SQLite索引损坏，需要受控恢复')


def create_app(*,session_resolver=shared_session_user,query_handler=request_query,start_scheduler=True):
    @asynccontextmanager
    async def lifespan(app):
        app.state.ready=False
        try:
            gate_ready()
            if start_scheduler:
                from .service import register_schedule_jobs
                register_schedule_jobs()
            app.state.ready=True
        except Exception:
            # No connection details, passwords or session values in responses/logs.
            app.state.ready=False
        try:yield
        finally:
            app.state.ready=False
            if start_scheduler:
                from backend.services.job_scheduler import remove_job
                remove_job('xc_daily_crawl')
    app=FastAPI(title='EVA XMP Metadata Broker',lifespan=lifespan)
    app.state.ready=False
    from backend.auth.origins import configured_origins
    app.add_middleware(CORSMiddleware,allow_origins=sorted(configured_origins()),
                       allow_credentials=True,allow_methods=['GET','POST','OPTIONS'],
                       allow_headers=['Content-Type','X-EVA-XMP-Broker-Hop'])
    @app.middleware('http')
    async def authenticate(request,call_next):
        if request.method=='OPTIONS' or request.url.path=='/api/health/live':return await call_next(request)
        try:
            policy.check_origin(request.headers.get('origin'))
            from backend.auth.service import SESSION_COOKIE
            user=await run_in_threadpool(session_resolver,request.cookies.get(SESSION_COOKIE))
            check_user(user)
            request.state.user=user
            if not request.app.state.ready:raise HTTPException(503,'素材服务未通过启动检查，未初始化数据库或调用XMP')
        except HTTPException as exc:return JSONResponse({'detail':exc.detail},status_code=exc.status_code)
        except Exception:return JSONResponse({'detail':'素材服务认证依赖不可用'},status_code=503)
        return await call_next(request)
    @app.get('/api/health/live')
    def live():return {'alive':True,'service':'xmp-broker','ready':app.state.ready}
    @app.post('/api/tools/xmp-creative/materials/resolve')
    def resolve(body:MaterialResolve,request:Request):return query_handler(request,body.local_ids,force=body.force)
    @app.post('/api/tools/xmp-creative/materials/lookup-url')
    def urls(body:MaterialUrls,request:Request):return query_handler(request,body.urls,urls=True)
    @app.get('/api/tools/xmp-creative/admin/status')
    def status(request:Request):
        if not manager(request.state.user):raise HTTPException(403,'素材服务管理仅限管理员')
        from .sync_lease import controller
        r=controller().check_owner(policy.node(),policy.host())
        return {'ready':app.state.ready,'sync_enabled':bool(r['enabled']),'lease_live':bool(r['live']),
                'fencing_token':r['fencing_token'],'lease_until':r['lease_until'],
                'schedule_enabled':os.getenv('XMP_SYNC_SCHEDULE_ENABLED')=='1'}
    @app.post('/api/tools/xmp-creative/crawl')
    def approved_user_crawl(body:CrawlRequest,request:Request):
        # The shared session already passed check_user above; ordinary approved
        # XMP colleagues may request a single centralized job, not a new owner.
        from .service import crawl_videos
        try:
            return crawl_videos(
                start_date=body.start_date, end_date=body.end_date,
                folder_type=body.folder_type, folder_ids=body.folder_ids,
                video_only=False, folder_name_contains=None, background=True,
            )
        except Exception as exc:
            raise HTTPException(409,'中央同步服务忙、租约不可用或配置未验收；未提交重复任务') from exc

    @app.post('/api/tools/xmp-creative/admin/sync')
    def sync(body:CrawlRequest,request:Request):
        if not manager(request.state.user):raise HTTPException(403,'只有管理员可请求指定服务同步')
        from .service import crawl_videos
        try:return crawl_videos(start_date=body.start_date,end_date=body.end_date,folder_ids=body.folder_ids,background=True)
        except Exception:raise HTTPException(409,'同步服务忙、租约不可用或配置未通过验收；未终止其他任务')
    return app
