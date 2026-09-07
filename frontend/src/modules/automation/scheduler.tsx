import type { AppModule } from '../types';
import SchedulerPage from '../../features/scheduler/SchedulerPage';
import SchedulerSettingsPage from '../../features/scheduler/SchedulerSettingsPage';

export const schedulerModule: AppModule = {
  id: 'scheduler',
  area: 'automation',
  routes: [
    { path: 'automation/scheduler', element: <SchedulerPage /> },
    { path: 'automation/scheduler/settings', element: <SchedulerSettingsPage /> },
  ],
};
