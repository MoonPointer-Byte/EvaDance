import type { AppModule } from '../types';
import DataAnalysisPage from '../../features/data-analysis/DataAnalysisPage';
import DataAnalysisSettingsPage from '../../features/data-analysis/DataAnalysisSettingsPage';

export const dataAnalysisModule: AppModule = {
  id: 'data-analysis',
  area: 'tools',
  routes: [
    { path: 'tools/data-analysis', element: <DataAnalysisPage /> },
    { path: 'tools/data-analysis/settings', element: <DataAnalysisSettingsPage /> },
  ],
};
