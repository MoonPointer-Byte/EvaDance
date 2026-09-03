import type { AppModule } from '../types';
import BiScraperPage from '../../pages/BiScraperPage';
import BiSourcesPage from '../../pages/BiSourcesPage';

export const biScraperModule: AppModule = {
  id: 'bi-scraper',
  area: 'tools',
  routes: [
    { path: 'tools/bi-scraper', element: <BiScraperPage /> },
    { path: 'tools/bi-scraper/sources', element: <BiSourcesPage /> },
  ],
};
