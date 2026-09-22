import { useEffect, useRef, useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import AmbientBackground from './AmbientBackground';
import { prefetchCatalog } from '../hooks/useCatalogModules';
import { useTheme } from '../theme/ThemeContext';
import { useAuth } from '../auth/AuthContext';

const USER_LINKS: Array<{ to: string; label: string; end?: boolean }> = [
  { to: '/', label: '介绍', end: true },
  { to: '/tools', label: '工具' },
  { to: '/automation', label: '自动化' },
  { to: '/drama', label: '短剧管理' },
  { to: '/agent', label: 'Agent' },
  { to: '/resources', label: '资源' },
];

const ADMIN_LINKS: Array<{ to: string; label: string; end?: boolean }> = [
  { to: '/profile', label: '用户权限管理', end: true },
  { to: '/drama/rules', label: '规则库管理', end: true },
];

/** 一级导航：不显示返回圆钮 */
const TOP_LEVEL = new Set(['/', '/tools', '/automation', '/drama', '/agent', '/resources']);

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
  const [searchParams] = useSearchParams();
  const { theme, toggleTheme } = useTheme();
  const { user, logout } = useAuth();
  const accountMenuRef = useRef<HTMLDivElement>(null);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);

  const isEmbed =
    searchParams.get('embed') === '1' ||
    searchParams.get('embed') === 'true' ||
    location.pathname.startsWith('/embed/');

  useEffect(() => {
    if (!isEmbed) prefetchCatalog();
  }, [isEmbed]);

  useEffect(() => {
    if (!accountMenuOpen) return;
    const closeOnOutsideClick = (event: MouseEvent) => {
      if (!accountMenuRef.current?.contains(event.target as Node)) setAccountMenuOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setAccountMenuOpen(false);
    };
    document.addEventListener('mousedown', closeOnOutsideClick);
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('mousedown', closeOnOutsideClick);
      document.removeEventListener('keydown', closeOnEscape);
    };
  }, [accountMenuOpen]);

  const leaveAccount = async () => {
    if (signingOut) return;
    setSigningOut(true);
    await logout();
  };

  const parentPath = user?.is_admin ? null : getParentPath(location.pathname);
  const wantsBack = parentPath != null && !isEmbed;
  const path = normalizePath(location.pathname);
  const isAgent = path === '/agent';
  const isVideoEdit = /^\/tools\/video-edit\/[^/]+$/.test(path);
  const isIntro = path === '/';
  const isWide =
    isEmbed ||
    path === '/' ||
    path === '/tools/data-analysis' ||
    path.startsWith('/tools/data-analysis/') ||
    path === '/dashboard/data-analysis' ||
    path.startsWith('/dashboard/data-analysis/') ||
    path === '/automation/auto-push' ||
    path.startsWith('/automation/auto-push/') ||
    path === '/tools/subtitle-extract' ||
    path.startsWith('/tools/subtitle-extract/') ||
    path === '/tools/video-edit' ||
    path.startsWith('/tools/video-edit/') ||
    path === '/tools/video-review' ||
    path.startsWith('/tools/video-review/') ||
    path === '/embed/video-review' ||
    path === '/drama' ||
    path === '/drama/rules';
  const navigationLinks = user?.is_admin ? ADMIN_LINKS : USER_LINKS;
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
    <div className={`app-shell${isEmbed ? ' app-shell--embed' : ''}`}>
      {!isEmbed ? <AmbientBackground /> : null}

      {!isEmbed ? (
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
              {navigationLinks.map((link) => (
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
              <div className="nav__account" ref={accountMenuRef}>
                <button
                  className={`nav__user${accountMenuOpen ? ' is-open' : ''}`}
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={accountMenuOpen}
                  onClick={() => setAccountMenuOpen((open) => !open)}
                >
                  <div className="nav__avatar">
                    {user?.avatar_text || user?.display_name?.[0] || '用'}
                  </div>
                  <span className="nav__user-name">{user?.display_name || '用户'}</span>
                  <span
                    className={`nav__account-arrow${accountMenuOpen ? ' is-open' : ''}`}
                    aria-hidden
                  >
                    ⌄
                  </span>
                </button>
                {accountMenuOpen && (
                  <div className="account-menu" role="menu">
                    <div className="account-menu__identity">
                      <div className="nav__avatar nav__avatar--lg">
                        {user?.avatar_text || user?.display_name?.[0] || '用'}
                      </div>
                      <div className="account-menu__who">
                        <strong>{user?.display_name}</strong>
                        <span>@{user?.username}</span>
                        <em className="account-menu__badge">
                          {user?.is_admin
                            ? '系统管理员'
                            : user?.access_level === 1
                              ? '一级用户'
                              : '二级用户'}
                        </em>
                      </div>
                    </div>
                    <div className="account-menu__facts">
                      <div>
                        <span>邮箱</span>
                        <strong title={user?.email || ''}>{user?.email || '—'}</strong>
                      </div>
                      <div>
                        <span>状态</span>
                        <strong className={user?.status === 1 ? 'is-ok' : 'is-bad'}>
                          {user?.status === 1 ? '正常' : '已禁用'}
                        </strong>
                      </div>
                      <div>
                        <span>权限</span>
                        <strong>
                          {`${user?.permissions.length || 0} 项能力`}
                        </strong>
                      </div>
                    </div>
                    <div className="account-menu__actions">
                      <button
                        type="button"
                        className="account-menu__primary"
                        role="menuitem"
                        onClick={() => {
                          setAccountMenuOpen(false);
                          navigate('/profile');
                        }}
                      >
                        {user?.is_admin ? '用户权限管理' : '个人中心'}
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        disabled={signingOut}
                        onClick={() => void leaveAccount()}
                      >
                        切换账户
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        className="account-menu__logout"
                        disabled={signingOut}
                        onClick={() => void leaveAccount()}
                      >
                        {signingOut ? '退出中…' : '退出登录'}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </nav>
        </div>
      </div>
      ) : null}

      <main
        className={`main${isAgent ? ' main--agent' : ''}${isVideoEdit ? ' main--video-edit' : ''}${isWide ? ' main--wide' : ''}${isEmbed ? ' main--embed' : ''}`}
      >
        {isIntro && !isEmbed ? (
          <Outlet />
        ) : (
          <div
            key={location.pathname + (isEmbed ? '?embed' : '')}
            className={`page-enter${pageReady || isEmbed ? ' is-ready' : ''}`}
          >
            <Outlet />
          </div>
        )}
      </main>
    </div>
  );
}
