import { Navigate, Route, Routes } from 'react-router-dom';
import AppLayout from './components/AppLayout';
import IntroPage from './pages/IntroPage';
import ToolsPage from './pages/ToolsPage';
import AutomationPage from './pages/AutomationPage';
import ProfilePage from './pages/ProfilePage';
import { collectModuleRoutes } from './modules/registry';

export default function App() {
  const featureRoutes = collectModuleRoutes();

  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<IntroPage />} />
        <Route path="tools" element={<ToolsPage />} />
        <Route path="automation" element={<AutomationPage />} />
        <Route path="profile" element={<ProfilePage />} />
        {featureRoutes.map((route) => (
          <Route key={String(route.path)} path={route.path} element={route.element} />
        ))}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
