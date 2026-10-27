"""Review-to-XMP planning. Production mutations are deliberately unavailable.

The official wire contract and recovery state machine run against an in-memory
simulator only. Routes cannot construct a production write transport. Releasing a
real adapter requires a separate authorization/semantics review, not an env switch.
"""
from __future__ import annotations
import copy
import hashlib
import json
import re
import time
from pathlib import Path

UPDATE_PATH = '/v1/media/material/update'
ACTIONS = {'reject': ('audit_status', -1), 'remark': ('remark', None), 'delete': ('is_deleted', 1)}
ISSUE_TYPES = {'小窗', '语种', '黑屏', '穿帮', '中国元素', '字幕', '连续性', '违规'}
PRODUCTION_BLOCKERS = ['真实 XMP 写入未获授权', '删除恢复机制与广告/共享素材依赖尚未确认', 'XMP 操作权限尚未验证']


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def classify(row, identity, version, reject_types=()):
    complete = (row.get('审核状态') == '已完成' and not row.get('备注/错误') and not row.get('异常类型')
                and bool(re.fullmatch(r'vr2:[a-f0-9]{64}', str(version or ''))) and row.get('审核版本') == version and row.get('审核结论') == row.get('总体判定'))
    if not complete: return 'failed', '审核未完成，不能作为内容不通过或历史完成证据'
    verdict = row.get('总体判定')
    if verdict in ('OK', '正常'): return 'normal', '审核正常'
    if verdict != '异常': return 'manual', '模型无法明确判定'
    if not identity or str(row.get('Local ID') or '') != str(identity.get('local_id')):
        return 'manual', '报告无法准确关联 Local ID'
    kinds = set(filter(None, re.split('[、,，]', str(row.get('问题类型') or ''))))
    # Existing blooper/subjective detectors favor recall. Never promote uncertainty.
    uncertain = any(x in ' '.join(str(v or '') for k,v in row.items() if k not in ('文件名','原始文件名','素材键')) for x in ('疑似', '可能', '无法', '不确定', '人工'))
    if kinds and kinds <= set(reject_types) and not uncertain:
        return 'rejected', '完整报告符合管理员配置的不通过问题策略'
    return 'manual', '问题需要人工确认或未配置自动不通过策略'


def collect_job(job, reject_types=()):
    """Server-owned XLSX + persisted identity snapshot; never trust client verdicts."""
    import openpyxl
    from .review_contract import report_outcome
    identities = job.get('materials') or []
    if 'materials' not in job and job.get('artifact_dir'):
        path = Path(job['artifact_dir'])/'material_identities.json'
        if path.is_file(): identities = json.loads(path.read_text())
    by_key = {x['asset_key']: x for x in identities}
    outcome = report_outcome(job.get('report_paths') or [], job.get('video_count'), job.get('review_version'))
    rows = []
    if not job.get('report_paths') or str(outcome.get('error_summary') or '').startswith('报告验证失败'):
        # Missing/corrupt reports must stay visible, but can never be confirmed for deletion.
        for index, identity in enumerate(identities):
            rows.append(dict(key=f'missing:{index}',local_id=str(identity.get('local_id') or ''),
                original_filename=identity.get('original_filename'),folder_name=identity.get('folder_name'),
                folder_id=identity.get('folder_id'),content_id=identity.get('md5_file_id'),job_id=job['job_id'],
                conclusion='审核未完成',category='failed',reason='报告缺失、损坏或未完成，不能作为清除依据',
                issue_types=None,issue_times=None,reviewed_at=job.get('finished_at'),report_idx=None,
                details={'审核状态':'未完成'},identity=identity,evidence_hash=digest([identity,'missing-report']),
                processing_status='不可处理',queued=False))
        return rows
    for report_idx, path in enumerate(job.get('report_paths') or []):
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet_idx, ws in enumerate(wb):
                values=ws.iter_rows(values_only=True);headers=list(next(values, ()))
                if '总体判定' not in headers: continue
                for row_idx, cells in enumerate(values, 2):
                    if not any(x is not None for x in cells): continue
                    row=dict(zip(headers,cells));identity=by_key.get(str(row.get('素材键') or ''))
                    category, reason=classify(row,identity,job.get('review_version'),reject_types)
                    # Broken count or report contract invalidates every row for cleanup.
                    if outcome['total'] != job.get('video_count') or outcome['total']==0 or str(outcome.get('error_summary') or '').startswith('报告验证失败'):
                        category,reason='failed','报告条数或持久化状态不一致'
                    if identity and (str(row.get('原始文件名') or '')!=identity.get('original_filename') or
                                     str(row.get('审核任务ID') or '')!=str(job['job_id'])):
                        category,reason='failed','报告与任务身份快照不一致'
                    key=f'{report_idx}:{sheet_idx}:{row_idx}'
                    rows.append(dict(key=key, local_id=str(row.get('Local ID') or ''),
                        original_filename=row.get('原始文件名') or row.get('文件名'),
                        folder_name=(identity or {}).get('folder_name'), folder_id=(identity or {}).get('folder_id'),
                        content_id=(identity or {}).get('md5_file_id'), job_id=job['job_id'],
                        conclusion=row.get('总体判定'), category=category, reason=reason,
                        issue_types=row.get('问题类型'), issue_times=row.get('问题时间点'),
                        reviewed_at=job.get('finished_at'), report_idx=report_idx, sheet_idx=sheet_idx,
                        details=row, identity=identity, evidence_hash=digest([row,identity,job.get('review_version')]),
                        processing_status={'normal':'无需处理','manual':'待人工复核','failed':'不可处理','rejected':'待处理'}[category], queued=False))
        finally: wb.close()
    return rows


def wire_payload(action, items, remark=''):
    if action not in ACTIONS: raise ValueError('不支持的素材处理操作')
    if not 1 <= len(items) <= 10: raise ValueError('每次修改必须为 1 至 10 条')
    if action=='remark' and (not remark.strip() or len(remark)>200): raise ValueError('备注需为 1 至 200 个字符')
    key,value=ACTIONS[action];seen=set();data=[]
    for item in items:
        lid=str(item.get('local_id') or '')
        if not re.fullmatch('[1-9][0-9]{0,19}',lid) or lid in seen: raise ValueError('Local ID 缺失或重复')
        seen.add(lid);data.append({'user_material_id':int(lid),'key':[key],key:remark if action=='remark' else value})
    return {'data':data}


def parse_update(response, ids):
    """HTTP status is intentionally irrelevant; missing/malformed/duplicate rows stay unknown."""
    results={str(lid):dict(status='状态未知',error='未获得有效的逐条确认') for lid in ids}
    if not isinstance(response,dict) or type(response.get('code')) is not int or response['code']!=0: return results
    data=response.get('data')
    if not isinstance(data,list): return results
    grouped={}
    for row in data:
        if isinstance(row,dict): grouped.setdefault(str(row.get('user_material_id')),[]).append(row)
    for lid, matches in grouped.items():
        if lid not in results or len(matches)!=1: continue
        row=matches[0];status=row.get('status')
        if type(status) is not int or status not in (0,1): continue
        results[lid]={'status':'处理成功' if status==0 else '处理失败','error':str(row.get('error_msg') or '')[:500], 'official_response':row}
    return results


def identity_blockers(item, fresh, *, operational=False):
    old=item.get('identity') or {};problems=[]
    if item['category']!='rejected': problems.append('只有确认审核不通过素材可以处理')
    if old.get('identity_status')!='official' or old.get('metadata_source') not in ('xmp_api','sync_cache'):
        problems.append('缺少可信官方身份，页面关联不能用于删除')
    if fresh.get('identity_status')!='official' or fresh.get('url_status')!='ready': problems.append('官方重新查询未成功')
    for key in ('local_id','material_id','md5_file_id','metadata_scope','original_filename','folder_id'):
        if old.get(key) is None or str(old.get(key))!=str(fresh.get(key)): problems.append(f'官方身份变化或缺失：{key}')
    if fresh.get('is_deleted') not in (0,'0'): problems.append('素材已删除或删除状态未知')
    if old.get('audit_status') is None or str(old.get('audit_status'))!=str(fresh.get('audit_status')): problems.append('XMP 审核状态已变化或未知')
    if operational:
        for key,label in [('enterprise_authorized','企业目录授权'),('can_modify','XMP 操作权限'),('dependency_clear','共享/广告依赖检查')]:
            if fresh.get(key) is not True: problems.append(label+'未通过')
    return problems


class Simulator:
    """No sockets, credentials, HTTP client or arbitrary transport callable."""
    def __init__(self, snapshots, outcomes=None):
        self.snapshots=copy.deepcopy(snapshots);self.outcomes=outcomes or {};self.calls=[]
    def update(self, payload):
        self.calls.append(copy.deepcopy(payload));data=[];timeout=False
        for row in payload['data']:
            lid=str(row['user_material_id']);mode=self.outcomes.get(lid,'success')
            if mode in ('success','timeout_applied'):
                for key in row['key']: self.snapshots[lid][key]=row[key]
            if mode.startswith('timeout'): timeout=True
            else: data.append({'user_material_id':int(lid),'status':0 if mode=='success' else 1,'error_msg':'' if mode=='success' else '模拟权限错误'})
        if timeout: raise TimeoutError('模拟请求超时')
        return {'code':0,'data':data}
    def lookup(self,lid): return copy.deepcopy(self.snapshots.get(lid,{}))


def reconciled(row, live, field, value):
    old=row.get('identity') or {}
    identity_keys=('local_id','material_id','md5_file_id','metadata_scope','original_filename','folder_id')
    return (all(old.get(k) is not None and str(old[k])==str(live.get(k)) for k in identity_keys)
            and live.get(field)==value)


def run_simulation(plan, simulator, *, persist=lambda p:None, now=time.monotonic, wait=time.sleep):
    if type(simulator) is not Simulator: raise PermissionError('本版本只接受内存 Mock，生产 XMP 写入已关闭')
    if plan['status']=='cancelled': return plan
    if plan['status']=='finished': return plan # idempotent replay
    action=plan['action'];field,value=ACTIONS[action]
    if action=='remark': value=plan['remark']
    pending=[]
    for row in plan['items']:
        if row['status'] in ('处理中','状态未知'):
            live=simulator.lookup(row['local_id'])
            row['status']='模拟成功' if reconciled(row,live,field,value) else '状态未知'
            row['reconciled']=True # never blindly resend an unknown mutation
        if row['status']=='待处理': pending.append(row)
    sent=[]
    for offset in range(0,len(pending),10):
        batch=pending[offset:offset+10]
        t=now();delay=max(0,(sent[-1]+1.6-t) if sent else 0,(sent[-40]+60-t) if len(sent)>=40 else 0)
        if delay: wait(delay)
        sent.append(now())
        payload=wire_payload(action,batch,plan.get('remark',''))
        for row in batch: row['status']='处理中'
        plan['status']='processing';persist(plan) # record intent before dispatch
        try: response=simulator.update(payload);result=parse_update(response,[r['local_id'] for r in batch])
        except TimeoutError: result={r['local_id']:{'status':'状态未知','error':'模拟超时；先查询当前状态'} for r in batch}
        for row in batch:
            row.update(result[row['local_id']]);state=row['status']
            if state=='处理成功': row['status']='模拟成功'
            elif state=='处理失败': row['status']='模拟失败'
            else:
                live=simulator.lookup(row['local_id']);row['reconciled']=True
                if reconciled(row,live,field,value): row['status']='模拟成功'
                # Missing material is not proof of deletion: permission may have changed.
        persist(plan)
    plan['status']='finished';persist(plan)
    return plan
