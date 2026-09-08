import type { ReactNode } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useAuth } from './AuthContext';

export default function PermissionGate({ permissionCode, moduleName, children }: { permissionCode: string; moduleName: string; children: ReactNode }) {
  const { user } = useAuth();
  const location = useLocation();
  if (user?.is_admin || user?.permissions.includes(permissionCode)) return <>{children}</>;
  const target = `/access/request?permission=${encodeURIComponent(permissionCode)}&module=${encodeURIComponent(moduleName)}&return=${encodeURIComponent(location.pathname)}`;
  return <div className="access-denied glass-surface"><div className="access-denied__icon">锁</div><h1>暂时没有访问权限</h1><p>你可以看到此功能，但当前账号尚未获得“{moduleName}”权限。</p><code>{permissionCode}</code><Link className="auth-submit" to={target}>向管理员申请权限</Link></div>;
}
