import type { AppModule } from '../types';
import NativeAllocationPage from '../../features/native-allocation/NativeAllocationPage';
import NativeAllocationSettingsPage from '../../features/native-allocation/NativeAllocationSettingsPage';

export const nativeAllocationModule: AppModule = {
  id: 'native-allocation',
  area: 'automation',
  routes: [
    { path: 'automation/native-allocation', element: <NativeAllocationPage /> },
    { path: 'automation/native-allocation/settings', element: <NativeAllocationSettingsPage /> },
  ],
};
