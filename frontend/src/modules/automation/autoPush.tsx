import type { AppModule } from '../types';
import AutoPushPage from '../../features/auto-push/AutoPushPage';
import AutoPushSettingsPage from '../../features/auto-push/AutoPushSettingsPage';

export const autoPushModule: AppModule = {
  id: 'auto-push',
  area: 'automation',
  routes: [
    { path: 'automation/auto-push', element: <AutoPushPage /> },
    { path: 'automation/auto-push/settings', element: <AutoPushSettingsPage /> },
  ],
};
