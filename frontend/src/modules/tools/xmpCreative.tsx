import type { AppModule } from '../types';
import XmpCreativePage from '../../features/xmp-creative/XmpCreativePage';
import XmpCreativeSettingsPage from '../../features/xmp-creative/XmpCreativeSettingsPage';

export const xmpCreativeModule: AppModule = {
  id: 'xmp-creative',
  area: 'tools',
  routes: [
    { path: 'tools/xmp-creative', element: <XmpCreativePage /> },
    { path: 'tools/xmp-creative/settings', element: <XmpCreativeSettingsPage /> },
  ],
};
