import type { AppModule } from '../types';
import AssignmentPage from '../../features/assignment/AssignmentPage';
import AssignmentSettingsPage from '../../features/assignment/AssignmentSettingsPage';

export const assignmentModule: AppModule = {
  id: 'assignment',
  area: 'automation',
  routes: [
    { path: 'automation/assignment', element: <AssignmentPage /> },
    { path: 'automation/assignment/settings', element: <AssignmentSettingsPage /> },
  ],
};
