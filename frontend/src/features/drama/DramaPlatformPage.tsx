import { useTheme } from '../../theme/ThemeContext';
import { useAuth } from '../../auth/AuthContext';
import { Link } from 'react-router-dom';

export default function DramaPlatformPage() {
  const { theme } = useTheme();
  const { user } = useAuth();
  const canManageRules = Boolean(user?.permissions.includes('drama.rule.manage'));

  return (
    <section className="drama-platform-shell">
      <header className="drama-platform-toolbar glass-surface">
        <div>
          <span className="drama-platform-kicker">EVA DANCE · DRAMA</span>
          <h1>短剧管理</h1>
        </div>
        {canManageRules ? <Link to="/drama/rules">规则库管理</Link> : null}
      </header>
      <iframe
        className="drama-platform-frame"
        title="短剧管理工作台"
        src={`/api/drama/ui/app?embedded=1&theme=${encodeURIComponent(theme)}`}
      />
    </section>
  );
}

export function DramaRulesPage() {
  const { theme } = useTheme();
  const { user } = useAuth();
  return (
    <section className="drama-platform-shell drama-platform-shell--rules">
      <header className="drama-platform-toolbar glass-surface">
        <div><span className="drama-platform-kicker">EVA DANCE · DRAMA</span><h1>短剧规则库</h1></div>
        <Link to={user?.is_admin ? '/profile' : '/drama'}>{user?.is_admin ? '返回用户权限管理' : '返回短剧工作台'}</Link>
      </header>
      <iframe
        className="drama-platform-frame"
        title="短剧规则库管理"
        src={`/api/drama/ui/rules-admin?theme=${encodeURIComponent(theme)}`}
      />
    </section>
  );
}
