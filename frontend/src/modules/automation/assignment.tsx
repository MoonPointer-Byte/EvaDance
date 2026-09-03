import type { AppModule } from '../types';
import AssignmentPage from '../../features/assignment/AssignmentPage';

export const assignmentModule: AppModule = {
  id: 'assignment',
  area: 'automation',
  routes: [{ path: 'automation/assignment', element: <AssignmentPage /> }],
};
