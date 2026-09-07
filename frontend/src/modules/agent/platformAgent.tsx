import type { AppModule } from '../types';
import AgentPage from '../../features/agent/AgentPage';
import AgentSettingsPage from '../../features/agent/AgentSettingsPage';

export const platformAgentModule: AppModule = {
  id: 'platform-agent',
  area: 'agent',
  routes: [
    { path: 'agent', element: <AgentPage /> },
    { path: 'agent/settings', element: <AgentSettingsPage /> },
  ],
};
