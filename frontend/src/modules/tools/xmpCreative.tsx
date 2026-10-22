import type { ReactNode } from 'react';
import { useAuth } from '../../auth/AuthContext';
import type { AppModule } from '../types';
import XmpCreativePage from '../../features/xmp-creative/XmpCreativePage';
import XmpCreativeSettingsPage from '../../features/xmp-creative/XmpCreativeSettingsPage';
import XmpCreativeCatalogPage from '../../features/xmp-creative/XmpCreativeCatalogPage';

function XmpManagerOnly({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  return user?.is_admin ? <>{children}</> : <div className="access-denied glass-surface"><h1>仅管理员可访问同步管理与配置</h1></div>;
}

export const xmpCreativeModule: AppModule = {
  id: 'xmp-creative',
  area: 'tools',
  routes: [
    { path: 'tools/xmp-creative', element: <XmpCreativeCatalogPage /> },
    { path: 'tools/xmp-creative/sync', element: <XmpManagerOnly><XmpCreativePage /></XmpManagerOnly> },
    { path: 'tools/xmp-creative/settings', element: <XmpManagerOnly><XmpCreativeSettingsPage /></XmpManagerOnly> },
  ],
};
