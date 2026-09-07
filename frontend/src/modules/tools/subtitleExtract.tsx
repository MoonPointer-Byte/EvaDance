import type { AppModule } from '../types';
import SubtitleExtractPage from '../../features/subtitle-extract/SubtitleExtractPage';
import SubtitleExtractSettingsPage from '../../features/subtitle-extract/SubtitleExtractSettingsPage';

export const subtitleExtractModule: AppModule = {
  id: 'subtitle-extract',
  area: 'tools',
  routes: [
    { path: 'tools/subtitle-extract', element: <SubtitleExtractPage /> },
    { path: 'tools/subtitle-extract/settings', element: <SubtitleExtractSettingsPage /> },
  ],
};
