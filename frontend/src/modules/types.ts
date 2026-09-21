import type { ReactNode } from 'react';
import type { RouteObject } from 'react-router-dom';

/** 前端功能模块声明：每人只改自己的 modules/<area>/<name>.tsx */
export interface AppModule {
  /** 唯一 id，建议与后端 catalog code 对齐 */
  id: string;
  /** 导航大类 */
  area: 'tools' | 'automation' | 'drama' | 'agent' | 'resources' | 'other';
  routes: RouteObject[];
  /** 可选：列表页之外的额外节点 */
  extras?: ReactNode;
}
