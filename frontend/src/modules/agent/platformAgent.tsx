import type { AppModule } from '../types';
import AgentPage from '../../features/agent/AgentPage';

export const platformAgentModule: AppModule = {
  id: 'platform-agent',
  area: 'agent',
  routes: [{ path: 'agent', element: <AgentPage /> }],
};
