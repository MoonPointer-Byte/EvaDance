import { Navigate, Route, Routes } from 'react-router-dom';
import AppLayout from './components/AppLayout';
import IntroPage from './pages/IntroPage';
import ToolsPage from './pages/ToolsPage';
import AutomationPage from './pages/AutomationPage';
import ProfilePage from './pages/ProfilePage';
import { appModules } from './modules/registry';
import { useAuth } from './auth/AuthContext';
import LoginPage from './pages/LoginPage';
import AccessRequestPage from './pages/AccessRequestPage';
import PermissionGate from './auth/PermissionGate';
import XmpCreativeSettingsPage from './features/xmp-creative/XmpCreativeSettingsPage';
import VideoReviewSettingsPage from './features/video-review/VideoReviewSettingsPage';
import { DramaRulesPage } from './features/drama/DramaPlatformPage';

function permissionFor(area: string, id: string) {
  if (area === 'drama') return 'drama.access';
  if (area === 'agent') return 'agent.platform-agent';
  if (area === 'resources') return 'resources.read';
  return `${area}.${id}`;
}

export default function App() {
  const { user, loading } = useAuth();
  const featureRoutes = appModules.flatMap((module) => module.routes.map((route) => ({
    ...route,
    element: <PermissionGate permissionCode={permissionFor(module.area, module.id)} moduleName={module.id}>{route.element}</PermissionGate>,
  })));

  if (loading) return <div className="auth-loading">正在验证登录状态…</div>;
  if (!user) return <LoginPage />;

  if (user.is_admin) {
    return (
      <Routes>
        <Route element={<AppLayout />}>
          <Route index element={<Navigate to="/profile" replace />} />
          <Route path="profile" element={<ProfilePage />} />
          <Route path="tools/xmp-creative/settings" element={<PermissionGate permissionCode="eva.account.manage" moduleName="公司XMP配置"><XmpCreativeSettingsPage /></PermissionGate>} />
          <Route path="tools/video-review/settings" element={<PermissionGate permissionCode="eva.account.manage" moduleName="公司视频审核配置"><VideoReviewSettingsPage /></PermissionGate>} />
          <Route
            path="drama/rules"
            element={<PermissionGate permissionCode="drama.rule.manage" moduleName="短剧规则库"><DramaRulesPage /></PermissionGate>}
          />
          <Route path="*" element={<Navigate to="/profile" replace />} />
        </Route>
      </Routes>
    );
  }

  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<IntroPage />} />
        <Route path="tools" element={<ToolsPage />} />
        <Route path="automation" element={<AutomationPage />} />
        <Route path="profile" element={<ProfilePage />} />
        <Route path="access/request" element={<AccessRequestPage />} />
        {featureRoutes.map((route) => (
          <Route key={String(route.path)} path={route.path} element={route.element} />
        ))}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
