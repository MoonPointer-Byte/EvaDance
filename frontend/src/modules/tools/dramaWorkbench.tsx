import type { AppModule } from '../types';
import DramaWorkbenchPage from '../../features/drama-workbench/DramaWorkbenchPage';

export const dramaWorkbenchModule: AppModule = {
  id: 'drama-workbench',
  area: 'tools',
  routes: [{ path: 'tools/drama-workbench', element: <DramaWorkbenchPage /> }],
};
