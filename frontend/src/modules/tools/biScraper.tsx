import type { AppModule } from '../types';
import BiScraperPage from '../../pages/BiScraperPage';
import BiSourcesPage from '../../pages/BiSourcesPage';
import ToolsSettingsPage from '../../features/tools/ToolsSettingsPage';

export const biScraperModule: AppModule = {
  id: 'bi-scraper',
  area: 'tools',
  routes: [
    { path: 'tools/bi-scraper', element: <BiScraperPage /> },
    { path: 'tools/bi-scraper/sources', element: <BiSourcesPage /> },
    { path: 'tools/settings', element: <ToolsSettingsPage /> },
  ],
};
