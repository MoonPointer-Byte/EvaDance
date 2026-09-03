import type { AppModule } from '../types';
import NativeAllocationPage from '../../features/native-allocation/NativeAllocationPage';

export const nativeAllocationModule: AppModule = {
  id: 'native-allocation',
  area: 'automation',
  routes: [{ path: 'automation/native-allocation', element: <NativeAllocationPage /> }],
};
