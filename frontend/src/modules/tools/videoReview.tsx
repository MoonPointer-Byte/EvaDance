import type { AppModule } from '../types';
import VideoReviewPage from '../../features/video-review/VideoReviewPage';
import VideoReviewSettingsPage from '../../features/video-review/VideoReviewSettingsPage';

export const videoReviewModule: AppModule = {
  id: 'video-review',
  area: 'tools',
  routes: [
    { path: 'tools/video-review', element: <VideoReviewPage /> },
    { path: 'tools/video-review/settings', element: <VideoReviewSettingsPage /> },
    { path: 'embed/video-review', element: <VideoReviewPage /> },
  ],
};
