import type { AppModule } from '../types';
import PlaceholderPage from '../../pages/PlaceholderPage';

export const csvViewerModule: AppModule = {
  id: 'csv-viewer',
  area: 'tools',
  routes: [
    {
      path: 'tools/csv-viewer',
      element: <PlaceholderPage title="CSV 预览器" description="后续接入在线预览与编辑" />,
    },
  ],
};
