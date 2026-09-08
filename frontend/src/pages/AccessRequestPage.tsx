import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api, type PermissionRequest } from '../api/client';

export default function AccessRequestPage() {
  const [params] = useSearchParams();
  const permission = params.get('permission') || '';
  const moduleName = params.get('module') || '该功能';
  const returnPath = params.get('return') || '/';
  const [reason, setReason] = useState('');
  const [requests, setRequests] = useState<PermissionRequest[]>([]);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const load = async () => { try { setRequests((await api.auth.permissionRequests()).items); } catch { /* 页面仍可提交 */ } };
  useEffect(() => { void load(); }, []);
  const pending = requests.some((item) => item.permission_code === permission && item.status === 'pending');
  const submit = async (event: FormEvent) => {
    event.preventDefault(); setError(''); setMessage('');
    try { await api.auth.requestPermission({ permission_code: permission, reason }); setMessage('申请已发送，等待管理员处理。'); await load(); }
    catch (err) { setError(err instanceof Error ? err.message : '申请失败'); }
  };
  return <div className="request-page"><section className="request-card glass-surface"><div className="access-denied__icon">锁</div><h1>申请“{moduleName}”权限</h1><p>当前账号没有此功能权限。提交后，管理员可在个人中心审批。</p><code>{permission}</code><form onSubmit={submit}><label>申请理由（选填）<textarea maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="说明你需要使用该功能的业务场景" /></label>{error && <div className="auth-message error">{error}</div>}{message && <div className="auth-message success">{message}</div>}<button className="auth-submit" disabled={!permission || pending}>{pending ? '申请处理中' : '发送申请'}</button><Link className="auth-switch" to={returnPath}>返回功能页</Link></form></section></div>;
}
