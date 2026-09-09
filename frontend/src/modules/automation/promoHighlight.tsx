import type { AppModule } from '../types';
import PromoHighlightPage from '../../features/promo-highlight/PromoHighlightPage';
import PromoHighlightSettingsPage from '../../features/promo-highlight/PromoHighlightSettingsPage';

export const promoHighlightModule: AppModule = {
  id: 'promo-highlight',
  area: 'automation',
  routes: [
    { path: 'automation/promo-highlight', element: <PromoHighlightPage /> },
    { path: 'automation/promo-highlight/settings', element: <PromoHighlightSettingsPage /> },
  ],
};
