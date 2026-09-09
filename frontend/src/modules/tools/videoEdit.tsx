import type { AppModule } from '../types';
import VideoEditPage from '../../features/video-edit/VideoEditPage';
import VideoEditProjectsPage from '../../features/video-edit/VideoEditProjectsPage';

export const videoEditModule: AppModule = {
  id: 'video-edit',
  area: 'tools',
  routes: [
    { path: 'tools/video-edit', element: <VideoEditProjectsPage /> },
    { path: 'tools/video-edit/:projectId', element: <VideoEditPage /> },
  ],
};
