import type { AppModule } from '../types';
import FeishuScraperPage from '../../pages/FeishuScraperPage';

export const feishuScraperModule: AppModule = {
  id: 'feishu-scraper',
  area: 'tools',
  routes: [{ path: 'tools/feishu-scraper', element: <FeishuScraperPage /> }],
};
