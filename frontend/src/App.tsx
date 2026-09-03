import { Navigate, Route, Routes } from 'react-router-dom';
import AppLayout from './components/AppLayout';
import IntroPage from './pages/IntroPage';
import ToolsPage from './pages/ToolsPage';
import BiScraperPage from './pages/BiScraperPage';
import BiSourcesPage from './pages/BiSourcesPage';
import FeishuScraperPage from './pages/FeishuScraperPage';
import AutomationPage from './pages/AutomationPage';
import AssignmentPage from './features/assignment/AssignmentPage';
import ResourcesPage from './pages/ResourcesPage';
import ResourcesAutomationPage from './pages/ResourcesAutomationPage';
import ResourcesAssignmentPage from './pages/ResourcesAssignmentPage';
import ResourcesToolsPage from './pages/ResourcesToolsPage';
import ProfilePage from './pages/ProfilePage';
import PlaceholderPage from './pages/PlaceholderPage';

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<IntroPage />} />
        <Route path="tools" element={<ToolsPage />} />
        <Route path="tools/bi-scraper" element={<BiScraperPage />} />
        <Route path="tools/bi-scraper/sources" element={<BiSourcesPage />} />
        <Route path="tools/feishu-scraper" element={<FeishuScraperPage />} />
        <Route
          path="tools/csv-viewer"
          element={<PlaceholderPage title="CSV 预览器" description="后续接入在线预览与编辑" />}
        />
        <Route path="automation" element={<AutomationPage />} />
        <Route path="automation/assignment" element={<AssignmentPage />} />
        <Route
          path="automation/scheduler"
          element={<PlaceholderPage title="定时任务调度" description="后续接入 Cron 流水线" />}
        />
        <Route
          path="agent"
          element={<PlaceholderPage title="Agent" description="AI Agent 工作流规划中" />}
        />
        <Route path="resources" element={<ResourcesPage />} />
        <Route path="resources/automation" element={<ResourcesAutomationPage />} />
        <Route path="resources/automation/assignment" element={<ResourcesAssignmentPage />} />
        <Route path="resources/automation/assignment/:date" element={<ResourcesAssignmentPage />} />
        <Route path="resources/tools" element={<ResourcesToolsPage />} />
        <Route path="resources/tools/:source" element={<ResourcesToolsPage />} />
        <Route path="resources/tools/:source/:date" element={<ResourcesToolsPage />} />
        <Route path="profile" element={<ProfilePage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
