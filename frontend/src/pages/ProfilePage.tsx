import { useEffect, useMemo, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import SectionHeader from '../components/SectionHeader';
import { useAuth } from '../auth/AuthContext';
import { api, type AuthUser, type PermissionItem, type PermissionRequest } from '../api/client';

const CATEGORY_LABELS: Record<string, string> = { tools: '工具', automation: '自动化', agent: '智能助手', resources: '资源' };
const CATEGORY_ORDER = ['tools', 'automation', 'agent', 'resources'];

export default function ProfilePage() {
  const { user, logout } = useAuth();
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [catalog, setCatalog] = useState<PermissionItem[]>([]);
  const [requests, setRequests] = useState<PermissionRequest[]>([]);
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState<number | null>(null);
  const [expandedUsers, setExpandedUsers] = useState<Set<number>>(new Set());
  const [expandedCategories, setExpandedCategories] = useState<Set<string>>(new Set());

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

  if (!user?.is_admin) return <>
    <SectionHeader title="个人中心" description="查看账号等级和已获得的功能权限" searchValue={query} onSearchChange={setQuery} searchPlaceholder="搜索权限…" />
    <div className="profile-grid"><section className="profile-card glass-surface"><div className="profile-identity"><div className="profile-avatar">{user?.avatar_text}</div><div><h2>{user?.display_name}</h2><p>@{user?.username} · {user?.access_level === 1 ? '一级用户' : '二级用户'}</p></div></div><dl><div><dt>邮箱</dt><dd>{user?.email}</dd></div><div><dt>账号状态</dt><dd>{user?.status === 1 ? '正常' : '已禁用'}</dd></div><div><dt>权限范围</dt><dd>{user?.access_level === 1 ? '全部功能' : `${user?.permissions.length || 0} 项功能`}</dd></div></dl><button className="profile-logout" onClick={() => void logout()}>退出登录</button></section>
      <section className="profile-card glass-surface"><h2>我的权限</h2><div className="permission-chips">{user?.access_level === 1 ? <span>全部功能权限</span> : user?.permissions.filter((p) => !query || permissionName(p).includes(query)).map((p) => <span key={p}>{permissionName(p)}</span>)}{user?.access_level === 2 && !user.permissions.length && <p className="meta">暂未获得业务功能权限，可在功能页面提交申请。</p>}</div></section></div>
  </>;

  return <>
    <SectionHeader title="用户权限管理" description="设置用户等级、审批权限申请并管理二级用户的功能权限" searchValue={query} onSearchChange={setQuery} searchPlaceholder="搜索用户…" />
    <section className="admin-access glass-surface"><div className="admin-access__heading"><h2>待处理权限申请</h2><p>批准后，对应功能会立即授权给二级用户。</p></div>
      {requests.filter((r) => r.status === 'pending').length === 0 ? <p className="meta request-empty">暂无待处理申请</p> : <div className="permission-request-list">{requests.filter((r) => r.status === 'pending').map((item) => <div className="permission-request" key={item.id}><div><strong>{item.display_name || item.username}</strong><span>申请「{item.permission_name || permissionName(item.permission_code)}」</span><p>{item.reason || '未填写申请理由'}</p></div><div><button disabled={saving === -item.id} onClick={() => void review(item.id, 'rejected')}>拒绝</button><button className="profile-save" disabled={saving === -item.id} onClick={() => void review(item.id, 'approved')}>批准</button></div></div>)}</div>}
    </section>
    <section className="admin-access glass-surface"><div className="admin-access__heading"><h2>全部用户</h2><p>点击用户展开栏目，再点击栏目查看其中的功能模块。</p></div>{error && <div className="auth-message error">{error}</div>}<div className="admin-user-list">
      {visibleUsers.map((item) => { const expanded = expandedUsers.has(item.id); return <article className="admin-user" key={item.id}><button className="admin-user__summary" onClick={() => toggleSet(setExpandedUsers, item.id)}><div><strong>{item.display_name}</strong><span>@{item.username} · {item.email}</span></div><div><span className={`level-badge level-${item.access_level}`}>{item.access_level === 1 ? '一级用户' : '二级用户'}</span><span>{expanded ? '收起 ▲' : '展开 ▼'}</span></div></button>
        {expanded && <div className="admin-user__details"><div className="user-controls"><label>用户等级<select value={item.access_level} onChange={(e) => { const level = Number(e.target.value) as 1 | 2; setUsers((rows) => rows.map((r) => r.id === item.id ? { ...r, access_level: level, permissions: level === 2 ? [] : r.permissions } : r)); }}><option value={1}>一级用户（全部权限）</option><option value={2}>二级用户（按需授权）</option></select></label><label className="status-toggle"><input type="checkbox" checked={item.status === 1} onChange={(e) => setUsers((rows) => rows.map((r) => r.id === item.id ? { ...r, status: e.target.checked ? 1 : 0 } : r))} />账号启用</label></div>
          {item.access_level === 1 ? <div className="level-all-note">一级用户自动拥有工具、自动化、智能助手和资源的全部权限。</div> : <div className="permission-categories">{CATEGORY_ORDER.map((category) => { const key = `${item.id}:${category}`; const open = expandedCategories.has(key); const items = catalog.filter((p) => p.category === category); return <div className="permission-category" key={category}><button onClick={() => toggleSet(setExpandedCategories, key)}><span>{CATEGORY_LABELS[category]}</span><span>{items.filter((p) => item.permissions.includes(p.code)).length}/{items.length} 已授权　{open ? '▲' : '▼'}</span></button>{open && <div className="permission-modules">{items.map((permission) => <label key={permission.code}><input type="checkbox" checked={item.permissions.includes(permission.code)} onChange={() => togglePermission(item.id, permission.code)} /><span>{permission.name}</span></label>)}</div>}</div>; })}</div>}
          <button className="profile-save" disabled={saving === item.id} onClick={() => void save(item)}>{saving === item.id ? '保存中…' : '保存用户设置'}</button></div>}
      </article>; })}
    </div></section>
  </>;
}
