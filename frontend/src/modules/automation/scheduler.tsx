import type { AppModule } from '../types';
import PlaceholderPage from '../../pages/PlaceholderPage';

export const schedulerModule: AppModule = {
  id: 'scheduler',
  area: 'automation',
  routes: [
    {
      path: 'automation/scheduler',
      element: <PlaceholderPage title="定时任务调度" description="后续接入 Cron 流水线" />,
    },
  ],
};
