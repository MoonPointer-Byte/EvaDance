import type { AppModule } from '../types';
import PlaceholderPage from '../../pages/PlaceholderPage';

export const assignAgentModule: AppModule = {
  id: 'assign-agent',
  area: 'agent',
  routes: [
    {
      path: 'agent',
      element: <PlaceholderPage title="Agent" description="AI Agent 工作流规划中" />,
    },
  ],
};
