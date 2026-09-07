import type { AppModule } from '../types';
import CsvViewerPage from '../../features/csv-viewer/CsvViewerPage';
import CsvViewerSettingsPage from '../../features/csv-viewer/CsvViewerSettingsPage';

export const csvViewerModule: AppModule = {
  id: 'csv-viewer',
  area: 'tools',
  routes: [
    { path: 'tools/csv-viewer', element: <CsvViewerPage /> },
    { path: 'tools/csv-viewer/settings', element: <CsvViewerSettingsPage /> },
  ],
};
