import { Link } from 'react-router-dom';
import { useEffect, useMemo, useState } from 'react';
import type { Dispatch, FormEvent, SetStateAction } from 'react';
import SectionHeader from '../components/SectionHeader';
import { useAuth } from '../auth/AuthContext';
import { api, type AuthUser, type PermissionItem, type PermissionRequest } from '../api/client';

const CATEGORY_LABELS: Record<string, string> = { tools: '工具', automation: '自动化', drama: '短剧管理', agent: '智能助手', resources: '资源' };
const CATEGORY_ORDER = ['tools', 'automation', 'drama', 'agent', 'resources'];

export default function ProfilePage() {
  const { user, refresh, logout } = useAuth();
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [catalog, setCatalog] = useState<PermissionItem[]>([]);
  const [requests, setRequests] = useState<PermissionRequest[]>([]);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState<number | null>(null);
  const [expandedUsers, setExpandedUsers] = useState<Set<number>>(new Set());
  const [expandedCategories, setExpandedCategories] = useState<Set<string>>(new Set());
  const [accountPanel, setAccountPanel] = useState<'name' | 'password' | null>(null);
  const [displayName, setDisplayName] = useState(user?.display_name || '');
  const [passwords, setPasswords] = useState({ current: '', next: '', confirm: '' });
  const [accountMessage, setAccountMessage] = useState('');
  const [accountError, setAccountError] = useState('');
  const [accountSaving, setAccountSaving] = useState(false);
  const [resetTarget, setResetTarget] = useState<AuthUser | null>(null);
  const [resetForm, setResetForm] = useState({ password: '', confirm: '' });
  const [resetError, setResetError] = useState('');
  const [resetNotice, setResetNotice] = useState('');
  useEffect(() => {
    if (user?.password_change_required) setAccountPanel('password');
  }, [user?.password_change_required]);


  useEffect(() => { setDisplayName(user?.display_name || ''); }, [user?.display_name]);

  const loadAdminData = async () => {
    if (!user?.is_admin) return;
    try {
      const [us, ps, rs] = await Promise.all([api.auth.users(), api.auth.permissions(), api.auth.permissionRequests()]);
      setUsers(us.items); setCatalog(ps.items); setRequests(rs.items);
    } catch (err) { setError(err instanceof Error ? err.message : '加载失败'); }
  };
  useEffect(() => { void loadAdminData(); }, [user?.is_admin]);
  useEffect(() => {
    if (user?.is_admin) return;
    void api.auth.permissions().then((result) => setCatalog(result.items)).catch(() => undefined);
  }, [user?.is_admin]);

  const visibleUsers = useMemo(() => {
    const q = query.trim().toLowerCase();
    return users.filter((item) => !item.is_admin && (!q || [item.username, item.display_name, item.email].some((v) => v.toLowerCase().includes(q))));
  }, [users, query]);
  const permissionName = (code: string) => catalog.find((item) => item.code === code)?.name || requests.find((item) => item.permission_code === code)?.permission_name || '未知功能';
  const grantedPermissions = useMemo(() => {
    if (!user || user.is_admin) return [];
    const available = user.access_level === 1 ? catalog : catalog.filter((item) => user.permissions.includes(item.code));
    const keyword = query.trim().toLowerCase();
    return keyword ? available.filter((item) => item.name.toLowerCase().includes(keyword)) : available;
  }, [catalog, query, user]);
  const toggleSet = <T,>(setter: Dispatch<SetStateAction<Set<T>>>, key: T) => setter((current) => { const next = new Set(current); next.has(key) ? next.delete(key) : next.add(key); return next; });
  const togglePermission = (userId: number, code: string) => setUsers((rows) => rows.map((item) => item.id !== userId ? item : ({ ...item, permissions: item.permissions.includes(code) ? item.permissions.filter((p) => p !== code) : [...item.permissions, code] })));

  const save = async (item: AuthUser) => {
    setSaving(item.id); setError('');
    try {
      const result = await api.auth.updateAccess(item.id, { status: item.status, access_level: item.access_level, permissions: item.permissions });
      setUsers((rows) => rows.map((row) => row.id === item.id ? result.user : row));
    } catch (err) { setError(err instanceof Error ? err.message : '保存失败'); }
    finally { setSaving(null); }
  };
  const review = async (requestId: number, decision: 'approved' | 'rejected') => {
    setSaving(-requestId); setError('');
    try { await api.auth.reviewPermission(requestId, decision); await loadAdminData(); }
    catch (err) { setError(err instanceof Error ? err.message : '审批失败'); }
    finally { setSaving(null); }
  };
  const submitAdminPassword = async (event: FormEvent) => {
    event.preventDefault();
    if (!resetTarget) return;
    setResetError('');
    if (resetForm.password !== resetForm.confirm) {
      setResetError('两次输入的新密码不一致'); return;
    }
    setSaving(resetTarget.id);
    try {
      await api.auth.adminResetPassword(resetTarget.id, resetForm.password);
      setResetNotice(`已重置 ${resetTarget.display_name} 的密码，并注销原有会话。请通过安全渠道通知用户首次登录后立即修改密码。`);
      setResetTarget(null);
      setResetForm({ password: '', confirm: '' });
    } catch (err) {
      setResetError(err instanceof Error ? err.message : '重置失败');
    } finally { setSaving(null); }
  };
  const saveDisplayName = async (event: FormEvent) => {
    event.preventDefault(); setAccountSaving(true); setAccountError(''); setAccountMessage('');
    try { await api.auth.updateProfile(displayName); await refresh(); setAccountMessage('显示名已更新'); setAccountPanel(null); }
    catch (err) { setAccountError(err instanceof Error ? err.message : '修改失败'); }
    finally { setAccountSaving(false); }
  };
  const savePassword = async (event: FormEvent) => {
    event.preventDefault(); setAccountError(''); setAccountMessage('');
    if (passwords.next !== passwords.confirm) { setAccountError('两次输入的新密码不一致'); return; }
    setAccountSaving(true);
    try { await api.auth.changePassword(passwords.current, passwords.next); await logout(); }
    catch (err) { setAccountError(err instanceof Error ? err.message : '修改失败'); setAccountSaving(false); }
  };
  if (!user) return null;
  const resetDialog = resetTarget && <div className="profile-dialog-backdrop" role="presentation">
    <section className="profile-dialog glass-surface" role="dialog" aria-modal="true" aria-labelledby="reset-dialog-title">
      <div className="profile-dialog__heading"><div><h2 id="reset-dialog-title">管理员重置密码</h2><p>{resetTarget.display_name} · {resetTarget.email}。原有登录会话将失效。</p></div><button type="button" aria-label="关闭" onClick={() => setResetTarget(null)}>×</button></div>
      {resetError && <div className="auth-message error" role="alert">{resetError}</div>}
      <form onSubmit={submitAdminPassword}>
        <label>设置临时密码<input type="password" autoComplete="new-password" minLength={12} maxLength={128} value={resetForm.password} onChange={e => setResetForm({ ...resetForm, password: e.target.value })} required /></label>
        <label>再次输入临时密码<input type="password" autoComplete="new-password" minLength={12} maxLength={128} value={resetForm.confirm} onChange={e => setResetForm({ ...resetForm, confirm: e.target.value })} required /></label>
        <p className="auth-hint">至少 12 个字符；用户必须在首次登录后修改此密码。请勿通过群聊传播。</p>
        <button className="auth-submit" disabled={saving === resetTarget.id}>{saving === resetTarget.id ? '重置中…' : '确认重置用户密码'}</button>
      </form>
    </section>
  </div>;
  const accountButtons = <div className="profile-account-actions"><button type="button" onClick={() => { setAccountPanel('name'); setAccountError(''); setAccountMessage(''); }}>更改显示名</button><button type="button" onClick={() => { setAccountPanel('password'); setAccountError(''); setAccountMessage(''); }}>更改密码</button></div>;
  const accountDialog = accountPanel && <div className="profile-dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setAccountPanel(null); }}><section className="profile-dialog glass-surface" role="dialog" aria-modal="true" aria-labelledby="account-dialog-title"><div className="profile-dialog__heading"><div><h2 id="account-dialog-title">{accountPanel === 'name' ? '更改显示名' : '更改密码'}</h2><p>{accountPanel === 'name' ? '新的显示名会同步更新头像文字。' : '修改成功后，所有设备需要使用新密码重新登录。'}</p></div><button type="button" aria-label="关闭" onClick={() => setAccountPanel(null)}>×</button></div>{accountError && <div className="auth-message error" role="alert">{accountError}</div>}{accountPanel === 'name' ? <form onSubmit={saveDisplayName}><label>显示名<input value={displayName} maxLength={128} autoFocus onChange={(event) => setDisplayName(event.target.value)} required /></label><button className="auth-submit" disabled={accountSaving}>{accountSaving ? '保存中…' : '保存显示名'}</button></form> : <form onSubmit={savePassword}><label>当前密码<input type="password" autoComplete="current-password" value={passwords.current} onChange={(event) => setPasswords({ ...passwords, current: event.target.value })} required /></label><label>新密码<input type="password" autoComplete="new-password" minLength={12} maxLength={128} value={passwords.next} onChange={(event) => setPasswords({ ...passwords, next: event.target.value })} required /></label><label>确认新密码<input type="password" autoComplete="new-password" minLength={12} maxLength={128} value={passwords.confirm} onChange={(event) => setPasswords({ ...passwords, confirm: event.target.value })} required /></label><p className="auth-hint">至少 12 个字符；不能使用常见密码，也不能与当前密码相同。</p><button className="auth-submit" disabled={accountSaving}>{accountSaving ? '修改中…' : '确认更改密码'}</button></form>}</section></div>;
  if (!user.is_admin) return <>
    {user.password_change_required && <div className="auth-message error" role="alert">管理员已重置你的密码。请先点击“更改密码”，用临时密码设置新密码后重新登录。</div>}
    <SectionHeader title="个人中心" searchValue={query} onSearchChange={setQuery} searchPlaceholder="搜索权限…" />
    <section className="profile-overview glass-surface">
      <div className="profile-overview__identity">
        <div className="profile-avatar">{user.avatar_text}</div>
        <div className="profile-overview__who">
          <h2>{user.display_name}</h2>
          <p>@{user.username}</p>
        </div>
        <span className={`level-badge level-${user.access_level}`}>
          {user.access_level === 1 ? '一级用户' : '二级用户'}
        </span>
      </div>
      <div className="profile-facts">
        <div><span>登录账号</span><strong>{user.username}</strong></div>
        <div><span>工作邮箱</span><strong>{user.email}</strong></div>
        <div>
          <span>账号状态</span>
          <strong className={user.status === 1 ? 'status-normal' : 'status-disabled'}>
            {user.status === 1 ? '正常' : '已禁用'}
          </strong>
        </div>
        <div>
          <span>权限范围</span>
          <strong>{user.access_level === 1 ? '全部功能' : `${user.permissions.length} 项功能`}</strong>
        </div>
      </div>
      {accountButtons}
      {accountMessage && <div className="auth-message success profile-account-message">{accountMessage}</div>}
    </section>
    <section className="profile-permissions glass-surface">
      <div className="profile-permissions__heading"><div><h2>我的权限</h2><p>{user.access_level === 1 ? '一级用户已自动获得平台全部功能权限。' : '以下是管理员已为你开放的功能。'}</p></div><span>{grantedPermissions.length} 项</span></div>
      <div className="profile-permission-groups">
        {CATEGORY_ORDER.map((category) => { const items = grantedPermissions.filter((item) => item.category === category); if (!items.length) return null; return <div className="profile-permission-group" key={category}><div className="profile-permission-group__title"><strong>{CATEGORY_LABELS[category]}</strong><span>{items.length} 项权限</span></div><div className="profile-permission-items">{items.map((item) => <div key={item.code}><span className="permission-check">✓</span><div><strong>{item.name}</strong><small>已授权</small></div></div>)}</div></div>; })}
        {!grantedPermissions.length && <div className="profile-permissions__empty">{query ? '没有符合搜索条件的权限。' : '暂未获得业务功能权限，可在对应功能页面提交申请。'}</div>}
      </div>
    </section>
    {accountDialog}
  </>;

  return <>
    <SectionHeader title="用户权限管理" searchValue={query} onSearchChange={setQuery} searchPlaceholder="搜索用户…" />
    <section className="admin-self-service glass-surface"><div><h2>管理员账号</h2><p>{user.display_name} · {user.email}</p></div>{accountButtons}</section>
    {accountMessage && <div className="auth-message success profile-account-message">{accountMessage}</div>}
    {resetNotice && <div className="auth-message success profile-account-message" role="status">{resetNotice}</div>}
    <section className="admin-access glass-surface"><div className="admin-access__heading"><h2>待处理权限申请</h2><p>批准后，对应功能会立即授权给二级用户。</p></div>
      {requests.filter((r) => r.status === 'pending').length === 0 ? <p className="meta request-empty">暂无待处理申请</p> : <div className="permission-request-list">{requests.filter((r) => r.status === 'pending').map((item) => <div className="permission-request" key={item.id}><div><strong>{item.display_name || item.username}</strong><span>申请「{item.permission_name || permissionName(item.permission_code)}」</span><p>{item.reason || '未填写申请理由'}</p></div><div><button disabled={saving === -item.id} onClick={() => void review(item.id, 'rejected')}>拒绝</button><button className="profile-save" disabled={saving === -item.id} onClick={() => void review(item.id, 'approved')}>批准</button></div></div>)}</div>}
    </section>
    <section className="admin-access glass-surface"><div className="admin-access__heading"><h2>全部用户</h2><p>点击用户展开栏目，再点击栏目查看其中的功能模块。</p></div>{error && <div className="auth-message error">{error}</div>}<div className="admin-user-list">
      {visibleUsers.map((item) => { const expanded = expandedUsers.has(item.id); return <article className="admin-user" key={item.id}><button className="admin-user__summary" onClick={() => toggleSet(setExpandedUsers, item.id)}><div><strong>{item.display_name}</strong><span>@{item.username} · {item.email}</span></div><div><span className={`level-badge level-${item.access_level}`}>{item.access_level === 1 ? '一级用户' : '二级用户'}</span><span>{expanded ? '收起 ▲' : '展开 ▼'}</span></div></button>
        {expanded && <div className="admin-user__details"><div className="user-controls"><label>用户等级<select value={item.access_level} onChange={(e) => { const level = Number(e.target.value) as 1 | 2; setUsers((rows) => rows.map((r) => r.id === item.id ? { ...r, access_level: level, permissions: level === 2 ? [] : r.permissions } : r)); }}><option value={1}>一级用户（全部权限）</option><option value={2}>二级用户（按需授权）</option></select></label><label className="status-toggle"><input type="checkbox" checked={item.status === 1} onChange={(e) => setUsers((rows) => rows.map((r) => r.id === item.id ? { ...r, status: e.target.checked ? 1 : 0 } : r))} />账号启用</label></div>
          {item.access_level === 1 ? <div className="level-all-note">一级用户自动拥有工具、自动化、短剧管理、智能助手和资源的全部权限。</div> : <div className="permission-categories">{CATEGORY_ORDER.map((category) => { const key = `${item.id}:${category}`; const open = expandedCategories.has(key); const items = catalog.filter((p) => p.category === category); return <div className="permission-category" key={category}><button onClick={() => toggleSet(setExpandedCategories, key)}><span>{CATEGORY_LABELS[category]}</span><span>{items.filter((p) => item.permissions.includes(p.code)).length}/{items.length} 已授权　{open ? '▲' : '▼'}</span></button>{open && <div className="permission-modules">{items.map((permission) => <label key={permission.code}><input type="checkbox" checked={item.permissions.includes(permission.code)} onChange={() => togglePermission(item.id, permission.code)} /><span>{permission.name}</span></label>)}</div>}</div>; })}</div>}
          <div className="admin-user-actions">
            <button type="button" className="auth-switch" disabled={saving === item.id} onClick={() => { setResetTarget(item); setResetError(''); setResetNotice(''); setResetForm({ password: '', confirm: '' }); }}>重置此用户密码</button>
            <button className="profile-save" disabled={saving === item.id} onClick={() => void save(item)}>{saving === item.id ? '保存中…' : '保存用户设置'}</button>
          </div></div>}
      </article>; })}
    </div></section>
    {accountDialog}
    {resetDialog}
  </>;
}
