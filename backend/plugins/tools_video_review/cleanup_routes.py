"""Local decisions and simulated XMP operations; no production update endpoint."""
from __future__ import annotations
import copy
import json
import re
import time
import uuid
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field
from backend.integrations.video_review import cleanup as core
from backend.plugins.tools_xmp_creative.materials import check_user, manager, request_query

router=APIRouter()

class Documents:
    """Existing MySQL table, fail closed on storage errors. Never runs ensure_schema/DDL."""
    def get(self,key):
        from backend.db import db_conn
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute('SELECT payload FROM pf_documents WHERE doc_key=%s',(key,));row=cur.fetchone()
            return json.loads(row['payload']) if row and isinstance(row['payload'],str) else (row or {}).get('payload') or {}
    def change(self,key,update):
        from backend.db import db_conn
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO pf_documents(doc_key,payload,updated_at,note) VALUES(%s,%s,NOW(),%s) ON DUPLICATE KEY UPDATE doc_key=doc_key",(key,'{}','视频审核异常处理（仅模拟）'))
            cur.execute('SELECT payload FROM pf_documents WHERE doc_key=%s FOR UPDATE',(key,));raw=cur.fetchone()['payload']
            state=json.loads(raw) if isinstance(raw,str) else raw
            result=update(state)
            cur.execute('UPDATE pf_documents SET payload=%s,updated_at=NOW() WHERE doc_key=%s',(json.dumps(state,ensure_ascii=False),key))
            return result

store=Documents()

def user(request, *, admin=False):
    actor=getattr(request.state,'user',None) or {};check_user(actor)
    if 'tools.video-review' not in actor.get('permissions',[]): raise HTTPException(403,'没有视频审核权限')
    if admin and not manager(actor): raise HTTPException(403,'异常素材处理只允许 EVA 管理员确认')
    return actor

def job_rows(request, job_id):
    from .routes import _ensure_job_readable
    job=_ensure_job_readable(request,job_id)
    from .service import get_job_materials
    job['materials']=get_job_materials(job_id)
    policy=store.get('vr-cleanup-policy')
    rows=core.collect_job(job,policy.get('reject_types',[]))
    state=store.get('vr-cleanup-job:'+core.digest(job_id)[:32])
    for row in rows:
        saved=state.get('decisions',{}).get(row['key'],{})
        if saved.get('evidence_hash')==row['evidence_hash']:
            if row['category'] not in ('normal','failed') and saved.get('category')=='rejected' and saved.get('confirmed') is True: row.update(category='rejected',reason='管理员已核对异常详情：'+saved['reason'])
            row['queued']=row['category']=='rejected' and saved.get('queued') is True
    return rows

class PolicyBody(BaseModel):
    reject_types:list[str]=Field(default_factory=list,max_length=8)

@router.get('/cleanup/policy')
def policy_get(request:Request):
    actor=user(request)
    return dict(reject_types=store.get('vr-cleanup-policy').get('reject_types',[]), issue_types=sorted(core.ISSUE_TYPES), can_manage=manager(actor), production_enabled=False)

@router.put('/cleanup/policy')
def policy_set(body:PolicyBody,request:Request):
    actor=user(request,admin=True)
    if not set(body.reject_types)<=core.ISSUE_TYPES: raise HTTPException(422,'未知问题类型')
    def change(state):
        state.update(reject_types=sorted(set(body.reject_types)),actor=actor['id'],updated=time.time())
        state.setdefault('events',[]).append(dict(actor=actor['id'],at=time.time(),reject_types=state['reject_types']))
        return state
    return store.change('vr-cleanup-policy',change)

@router.get('/jobs/{job_id}/cleanup')
def list_rows(job_id:str,request:Request):
    actor=user(request)
    rows=job_rows(request,job_id)
    plans=[]
    if manager(actor):
        state=store.get('vr-cleanup-job:'+core.digest(job_id)[:32])
        for plan_id in reversed(state.get('plans',[])[-30:]):
            plan=store.get('vr-cleanup-plan:'+uuid.UUID(plan_id).hex)
            if plan.get('actor')==actor['id']: plans.append({k:plan[k] for k in ('id','action','status','created')})
    return dict(items=rows, plans=plans, can_manage=manager(actor), production_enabled=False, blockers=core.PRODUCTION_BLOCKERS)

class DecisionBody(BaseModel):
    key:str
    evidence_hash:str
    queued:bool=False
    confirm_rejected:bool=False
    reason:str=Field(default='',max_length=500)

@router.post('/jobs/{job_id}/cleanup/decision')
def decision(job_id:str,body:DecisionBody,request:Request):
    actor=user(request,admin=True);rows=job_rows(request,job_id)
    row=next((r for r in rows if r['key']==body.key and r['evidence_hash']==body.evidence_hash),None)
    if not row: raise HTTPException(409,'报告证据已变化，请刷新')
    if row['category'] in ('normal','failed'): raise HTTPException(409,'正常和审核失败素材不能进入清除清单')
    if body.confirm_rejected and not body.reason.strip(): raise HTTPException(422,'请填写人工确认依据')
    if body.queued and row['category']!='rejected' and not body.confirm_rejected: raise HTTPException(409,'请先确认审核不通过')
    def update(state):
        previous=state.get('decisions',{}).get(body.key,{})
        saved=dict(confirmed=body.confirm_rejected or (previous.get('confirmed') is True and previous.get('evidence_hash')==body.evidence_hash),evidence_hash=body.evidence_hash,queued=body.queued,category='rejected' if body.confirm_rejected or row['category']=='rejected' else 'manual',reason=body.reason.strip() or row['reason'],actor=actor['id'],at=time.time())
        state.setdefault('decisions',{})[body.key]=saved
        state.setdefault('events',[]).append(dict(key=body.key,**saved))
        return {'ok':True}
    return store.change('vr-cleanup-job:'+core.digest(job_id)[:32],update)

class PlanBody(BaseModel):
    request_id:uuid.UUID
    action:str
    keys:list[str]=Field(min_length=1,max_length=100)
    remark:str=Field(default='',max_length=200)


def fresh_rows(request,rows):
    ids=[r['local_id'] for r in rows if (r.get('identity') or {}).get('identity_status')=='official']
    if not ids: return {}
    return {r['local_id']:r for r in request_query(request,ids,force=True)['items']}

@router.post('/jobs/{job_id}/cleanup/preview')
def preview(job_id:str,body:PlanBody,request:Request):
    actor=user(request,admin=True)
    if len(set(body.keys))!=len(body.keys): raise HTTPException(422,'素材不能重复')
    rows={r['key']:r for r in job_rows(request,job_id)}
    if any(k not in rows or not rows[k]['queued'] for k in body.keys): raise HTTPException(409,'清单变化或包含未入选素材，请刷新')
    chosen=[rows[k] for k in body.keys]
    if len({r['local_id'] for r in chosen})!=len(chosen): raise HTTPException(422,'同一清单不能重复处理相同 Local ID')
    try:
        for i in range(0,len(chosen),10): core.wire_payload(body.action,chosen[i:i+10],body.remark)
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc
    try: fresh=fresh_rows(request,chosen);query_error=None
    except HTTPException as exc: fresh={};query_error=str(exc.detail)
    items=[]
    for row in chosen:
        current=fresh.get(row['local_id'],{})
        blockers=core.identity_blockers(row,current)
        if body.action=='reject' and current.get('audit_status') in (-2,'-2'): blockers.append('文件夹未启用 XMP 素材审核，不能映射审核不通过')
        if query_error: blockers.append(query_error)
        items.append(dict(row,status='待处理' if not blockers else '已阻止',blockers=blockers,fresh=current))
    fingerprint=core.digest([job_id,body.action,body.keys,body.remark,[(r['key'],r['evidence_hash']) for r in chosen]])
    key='vr-cleanup-plan:'+body.request_id.hex
    def create(state):
        if state:
            if state.get('actor')!=actor['id'] or state.get('fingerprint')!=fingerprint: raise HTTPException(409,'请求 ID 已用于另一份清单')
            return state
        state.update(id=str(body.request_id),job_id=job_id,actor=actor['id'],fingerprint=fingerprint,
                     action=body.action,remark=body.remark,items=items,status='pending',created=time.time(),expires=time.time()+600,
                     production_enabled=False,production_blockers=core.PRODUCTION_BLOCKERS,
                     confirmation=f'模拟处理 {len(items)} 条',events=[dict(at=time.time(),actor=actor['id'],event='preview')])
        state['preview_hash']=core.digest([state['fingerprint'],state['items'],state['created']])
        return state
    plan=store.change(key,create)
    def remember(state):
        plans=state.setdefault('plans',[])
        if plan['id'] not in plans: plans.append(plan['id'])
    store.change('vr-cleanup-job:'+core.digest(job_id)[:32],remember)
    return plan

class ConfirmBody(BaseModel):
    preview_hash:str
    confirmation:str

@router.get('/cleanup/plans/{plan_id}')
def plan_get(plan_id:uuid.UUID,request:Request):
    actor=user(request,admin=True);plan=store.get('vr-cleanup-plan:'+plan_id.hex)
    if not plan or plan.get('actor')!=actor['id']: raise HTTPException(404,'处理清单不存在')
    return plan

@router.post('/cleanup/plans/{plan_id}/simulate')
def simulate(plan_id:uuid.UUID,body:ConfirmBody,request:Request):
    actor=user(request,admin=True);key='vr-cleanup-plan:'+plan_id.hex;plan=store.get(key)
    if not plan or plan.get('actor')!=actor['id']: raise HTTPException(404,'处理清单不存在')
    if body.preview_hash!=plan['preview_hash'] or body.confirmation!=plan['confirmation']: raise HTTPException(409,'确认内容与预览不一致')
    if plan['status'] in ('finished','cancelled'): return plan
    if time.time()>plan['expires']: raise HTTPException(409,'清单预览已过期，请重新预览')
    current={r['key']:r for r in job_rows(request,plan['job_id'])}
    if any(r['key'] not in current or current[r['key']]['evidence_hash']!=r['evidence_hash'] or not current[r['key']]['queued'] for r in plan['items']): raise HTTPException(409,'报告或待处理清单已变化')
    fresh=fresh_rows(request,plan['items'])
    def execute(state):
        if state['status'] in ('finished','cancelled'): return state
        for row in state['items']:
            blockers=core.identity_blockers(current[row['key']],fresh.get(row['local_id'],{}))
            if state['action']=='reject' and fresh.get(row['local_id'],{}).get('audit_status') in (-2,'-2'): blockers.append('文件夹审核未启用')
            if blockers: row.update(status='已阻止',blockers=blockers)
        mock=core.Simulator(fresh)
        core.run_simulation(state,mock)
        state.setdefault('events',[]).append(dict(at=time.time(),actor=actor['id'],event='simulation',responses=[dict(local_id=r['local_id'],status=r['status'],response=r.get('official_response')) for r in state['items']]))
        return state
    return store.change(key,execute)

@router.post('/cleanup/plans/{plan_id}/cancel')
def cancel(plan_id:uuid.UUID,request:Request):
    actor=user(request,admin=True)
    def update(state):
        if not state or state.get('actor')!=actor['id']: raise HTTPException(404,'清单不存在')
        if state['status']!='pending': raise HTTPException(409,'只能取消待处理清单')
        state['status']='cancelled'
        for row in state['items']:
            if row['status']=='待处理': row['status']='已取消'
        state['events'].append(dict(at=time.time(),actor=actor['id'],event='cancel'))
        return state
    return store.change('vr-cleanup-plan:'+plan_id.hex,update)

@router.post('/cleanup/plans/{plan_id}/execute')
def execute_blocked(plan_id:uuid.UUID,request:Request):
    user(request,admin=True)
    raise HTTPException(403,'本版本不允许真实 XMP 写入；只可预览和模拟。需另行授权、核实恢复及广告依赖后发布受控实现。')
