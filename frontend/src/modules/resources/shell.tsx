import type { AppModule } from '../types';
import ResourcesPage from '../../pages/ResourcesPage';
import ResourcesAutomationPage from '../../pages/ResourcesAutomationPage';
import ResourcesAssignmentPage from '../../pages/ResourcesAssignmentPage';
import ResourcesToolsPage from '../../pages/ResourcesToolsPage';

/** 资源中心壳层路由（平台公共）。 */
export const resourcesModule: AppModule = {
  id: 'resources-shell',
  area: 'resources',
  routes: [
    { path: 'resources', element: <ResourcesPage /> },
    { path: 'resources/automation', element: <ResourcesAutomationPage /> },
    { path: 'resources/automation/assignment', element: <ResourcesAssignmentPage /> },
    { path: 'resources/automation/assignment/:date', element: <ResourcesAssignmentPage /> },
    { path: 'resources/tools', element: <ResourcesToolsPage /> },
    { path: 'resources/tools/:source', element: <ResourcesToolsPage /> },
    { path: 'resources/tools/:source/:date', element: <ResourcesToolsPage /> },
  ],
};
