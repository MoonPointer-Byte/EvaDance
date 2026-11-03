import type { AppModule } from '../types';
import DramaPlatformPage, { DramaRulesPage } from '../../features/drama/DramaPlatformPage';

export const dramaPlatformModule: AppModule = {
  id: 'drama',
  area: 'drama',
  routes: [
    { path: 'drama', element: <DramaPlatformPage /> },
    {
      path: 'drama/rules',
      element: <DramaRulesPage />,
    },
  ],
};
