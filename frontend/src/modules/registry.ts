import type { AppModule } from './types';
import { biScraperModule } from './tools/biScraper';
import { feishuScraperModule } from './tools/feishuScraper';
import { csvViewerModule } from './tools/csvViewer';
import { dataAnalysisModule } from './tools/dataAnalysis';
import { subtitleExtractModule } from './tools/subtitleExtract';
import { videoReviewModule } from './tools/videoReview';
import { videoEditModule } from './tools/videoEdit';
import { dramaWorkbenchModule } from './tools/dramaWorkbench';
import { assignmentModule } from './automation/assignment';
import { schedulerModule } from './automation/scheduler';
import { platformAgentModule } from './agent/platformAgent';
import { resourcesModule } from './resources/shell';
import { nativeAllocationModule } from './automation/nativeAllocation';
import { autoPushModule } from './automation/autoPush';
import { promoHighlightModule } from './automation/promoHighlight';
import { xmpCreativeModule } from './tools/xmpCreative';

/**
 * 汇总所有功能模块。
 * 新功能：新增 modules/... 文件，并在此数组追加一行（尽量只冲突这一行）。
 */
export const appModules: AppModule[] = [
  biScraperModule,
  feishuScraperModule,
  csvViewerModule,
  dataAnalysisModule,
  subtitleExtractModule,
  videoReviewModule,
  videoEditModule,
  dramaWorkbenchModule,
  xmpCreativeModule,
  assignmentModule,
  schedulerModule,
  platformAgentModule,
  resourcesModule,
  nativeAllocationModule,
  autoPushModule,
  promoHighlightModule,
];

export function collectModuleRoutes() {
  return appModules.flatMap((m) => m.routes);
}
