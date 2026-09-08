import { useEffect, useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import AmbientBackground from './AmbientBackground';
import { prefetchCatalog } from '../hooks/useCatalogModules';
import { useTheme } from '../theme/ThemeContext';
import { useAuth } from '../auth/AuthContext';

const LINKS = [
  { to: '/', label: '介绍', end: true },
  { to: '/tools', label: '工具' },
  { to: '/automation', label: '自动化' },
  { to: '/agent', label: 'Agent' },
  { to: '/resources', label: '资源' },
];

/** 一级导航：不显示返回圆钮 */
const TOP_LEVEL = new Set(['/', '/tools', '/automation', '/agent', '/resources']);

function normalizePath(pathname: string) {
  if (!pathname || pathname === '/') return '/';
  return pathname.replace(/\/+$/, '') || '/';
}

/** 返回上一级路径；一级页返回 null */
function getParentPath(pathname: string): string | null {
  const path = normalizePath(pathname);
  if (TOP_LEVEL.has(path)) return null;
  const parts = path.split('/').filter(Boolean);
  if (parts.length <= 1) return '/';
  return `/${parts.slice(0, -1).join('/')}`;
}

export default function AppLayout() {
  const navigate = useNavigate();
  const location = useLocation();
  const { theme, toggleTheme } = useTheme();
  const { user } = useAuth();

  useEffect(() => {
    prefetchCatalog();
  }, []);

  const parentPath = user?.is_admin ? null : getParentPath(location.pathname);
  const wantsBack = parentPath != null;
  const path = normalizePath(location.pathname);
  const isAgent = path === '/agent';
  const isIntro = path === '/';
  const isWide =
    path === '/' ||
    path === '/tools/data-analysis' ||
    path.startsWith('/tools/data-analysis/') ||
    path === '/dashboard/data-analysis' ||
    path.startsWith('/dashboard/data-analysis/') ||
    path === '/automation/auto-push' ||
    path.startsWith('/automation/auto-push/') ||
    path === '/tools/subtitle-extract' ||
    path.startsWith('/tools/subtitle-extract/');
  /** 先以收起态挂载，下一帧再展开，避免路由切换同帧直接 is-visible 造成卡顿 */
  const [backVisible, setBackVisible] = useState(false);
  const [pageReady, setPageReady] = useState(false);

  useEffect(() => {
    if (!wantsBack) {
      setBackVisible(false);
      return;
    }
    setBackVisible(false);
    let inner = 0;
    const outer = requestAnimationFrame(() => {
      inner = requestAnimationFrame(() => setBackVisible(true));
    });
    return () => {
      cancelAnimationFrame(outer);
      cancelAnimationFrame(inner);
    };
  }, [wantsBack, location.pathname]);

  useEffect(() => {
    if (isIntro) {
      setPageReady(true);
      return;
    }
    setPageReady(false);
    let inner = 0;
    const outer = requestAnimationFrame(() => {
      inner = requestAnimationFrame(() => setPageReady(true));
    });
    return () => {
      cancelAnimationFrame(outer);
      cancelAnimationFrame(inner);
    };
  }, [location.pathname, isIntro]);

  return (
    <div className="app-shell">
      <AmbientBackground />

      <div className="nav-wrapper">
        <div className={`nav-cluster${wantsBack ? ' is-deep' : ''}`}>
          <button
            type="button"
            className={`nav-back${backVisible ? ' is-visible' : ''}`}
            aria-hidden={!backVisible}
            tabIndex={backVisible ? 0 : -1}
            disabled={!backVisible}
            aria-label="返回上一级"
            title="返回上一级"
            onClick={() => {
              if (parentPath != null) navigate(parentPath);
            }}
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden>
              <path
                d="M15 6L9 12l6 6"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>

          <nav className="nav">
            <div className="nav__brand">
              <div className="nav__brand-icon">ED</div>
              <span>EvaDance</span>
            </div>
            <div className="nav__links">
              {!user?.is_admin && LINKS.map((link) => (
                <NavLink
                  key={link.to}
                  to={link.to}
                  end={link.end}
                  className={({ isActive }) => `nav__link${isActive ? ' active' : ''}`}
                >
                  {link.label}
                </NavLink>
              ))}
            </div>
            <div className="nav__actions">
              <button
                className="nav__theme-btn"
                type="button"
                onClick={toggleTheme}
                aria-label={theme === 'dark' ? '切换到白日模式' : '切换到黑夜模式'}
                title={theme === 'dark' ? '白日模式' : '黑夜模式'}
              >
                {theme === 'dark' ? '☀' : '☾'}
              </button>
              <button className="nav__user" type="button" onClick={() => navigate('/profile')}>
                <div className="nav__avatar">{user?.avatar_text || user?.display_name?.[0] || '用'}</div>
                <span>{user?.display_name || '用户'}</span>
              </button>
            </div>
          </nav>
        </div>
      </div>

      <main className={`main${isAgent ? ' main--agent' : ''}${isWide ? ' main--wide' : ''}`}>
        {isIntro ? (
          <Outlet />
        ) : (
          <div
            key={location.pathname}
            className={`page-enter${pageReady ? ' is-ready' : ''}`}
          >
            <Outlet />
          </div>
        )}
      </main>
    </div>
  );
}
