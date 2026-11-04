import { useState } from 'react';
import type { FormEvent } from 'react';
import { useAuth } from '../auth/AuthContext';
import AmbientBackground from '../components/AmbientBackground';

export default function LoginPage() {
  const { login, register } = useAuth();
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [accountType, setAccountType] = useState<'user' | 'admin'>('user');
  const [form, setForm] = useState({ username: '', password: '', display_name: '', email: '' });
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true); setError(''); setNotice('');
    try {
      if (mode === 'register') {
        await register(form);
        setNotice('注册成功，请使用用户账号登录。权限需要管理员分配。');
        setMode('login');
      } else {
        await login(form.username, form.password, accountType);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '操作失败');
    } finally { setBusy(false); }
  };

  return (
    <div className="auth-page">
      <AmbientBackground />
      <form className="auth-card glass-surface" onSubmit={submit}>
        <div className="auth-brand"><span>ED</span><div><h1>EvaDance</h1></div></div>
        {mode === 'login' && <div className="auth-type-tabs" role="tablist" aria-label="登录类型">
          <button type="button" role="tab" aria-selected={accountType === 'user'} className={accountType === 'user' ? 'active' : ''} onClick={() => { setAccountType('user'); setError(''); }}>用户登录</button>
          <button type="button" role="tab" aria-selected={accountType === 'admin'} className={accountType === 'admin' ? 'active' : ''} onClick={() => { setAccountType('admin'); setError(''); }}>管理员登录</button>
        </div>}
        <h2>{mode === 'register' ? '注册用户账号' : accountType === 'admin' ? '管理员后台登录' : '用户账号登录'}</h2>
          {mode === 'register' && <>
            <label>显示名<input autoComplete="name" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} required /></label>
            <label>工作邮箱<input type="email" autoComplete="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required /></label>
          </>}
          <label>账号<input autoComplete="username" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} required /></label>
          <label>密码<input type="password" autoComplete={mode === 'login' ? 'current-password' : 'new-password'} minLength={mode === 'register' ? 12 : undefined} maxLength={128} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required /></label>
          {mode === 'register' && <p className="auth-hint">至少 12 个字符，支持长密码短语；请勿使用常见密码。</p>}
        {error && <div className="auth-message error" role="alert">{error}</div>}
        {notice && <div className="auth-message success" role="status">{notice}</div>}
        <button className="auth-submit" disabled={busy}>{busy ? '处理中…' : mode === 'register' ? '创建账号' : '登录'}</button>
        {(mode === 'register' || accountType === 'user') && <button className="auth-switch" type="button" onClick={() => { setMode(mode === 'login' ? 'register' : 'login'); setAccountType('user'); setError(''); }}>
            {mode === 'login' ? '没有账号？注册' : '已有账号？返回用户登录'}
          </button>}
      </form>
    </div>
  );
}
