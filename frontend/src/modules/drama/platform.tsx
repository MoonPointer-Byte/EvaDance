import type { AppModule } from '../types';
import DramaPlatformPage, { DramaRulesPage } from '../../features/drama/DramaPlatformPage';
import PermissionGate from '../../auth/PermissionGate';

export const dramaPlatformModule: AppModule = {
  id: 'drama',
  area: 'drama',
  routes: [
    { path: 'drama', element: <DramaPlatformPage /> },
    {
      path: 'drama/rules',
      element: <PermissionGate permissionCode="drama.rule.manage" moduleName="短剧规则库"><DramaRulesPage /></PermissionGate>,
    },
  ],
};
