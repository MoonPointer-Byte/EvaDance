import type { AppModule } from './types';
import { biScraperModule } from './tools/biScraper';
import { feishuScraperModule } from './tools/feishuScraper';
import { csvViewerModule } from './tools/csvViewer';
import { assignmentModule } from './automation/assignment';
import { schedulerModule } from './automation/scheduler';
import { platformAgentModule } from './agent/platformAgent';
import { resourcesModule } from './resources/shell';
import { nativeAllocationModule } from './automation/nativeAllocation';

/**
 * 汇总所有功能模块。
 * 新功能：新增 modules/... 文件，并在此数组追加一行（尽量只冲突这一行）。
 */
export const appModules: AppModule[] = [
  biScraperModule,
  feishuScraperModule,
  csvViewerModule,
  assignmentModule,
  schedulerModule,
  platformAgentModule,
  resourcesModule,
  nativeAllocationModule,
];

export function collectModuleRoutes() {
  return appModules.flatMap((m) => m.routes);
}
