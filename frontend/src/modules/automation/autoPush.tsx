import type { AppModule } from '../types';
import AutoPushPage from '../../features/auto-push/AutoPushPage';

export const autoPushModule: AppModule = {
  id: 'auto-push',
  area: 'automation',
  routes: [{ path: 'automation/auto-push', element: <AutoPushPage /> }],
};
