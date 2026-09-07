# EvaDance plugin templates

## Backend `manifest.py`

```python
from __future__ import annotations

from backend.plugins.registry import PluginManifest, RouterMount
from backend.plugins.tools_example.routes import router


def build_manifest() -> PluginManifest:
    return PluginManifest(
        id="tools_example",
        modules=[
            {
                "code": "example",
                "name": "示例工具",
                "description": "并行开发示例",
                "category": "tools",  # tools | automation | agent
            "status": "ready",   # ready | beta | new | test
            "icon": "database",  # catalog may ignore; UI icons are by category
            "route_path": "/tools/example",
            "allowed": True,
            }
        ],
        routers=[
            RouterMount(router, prefix="/api/tools/example", tags=["工具-example"]),
        ],
    )
```

## Backend `routes.py`

```python
from fastapi import APIRouter

router = APIRouter()


@router.get("/ping")
def ping():
    return {"ok": True}
```

## Frontend module

```tsx
import type { AppModule } from '../types';
import ExamplePage from '../../features/example/ExamplePage';

export const exampleModule: AppModule = {
  id: 'example',
  area: 'tools',
  routes: [{ path: 'tools/example', element: <ExamplePage /> }],
};
```

## `registry.ts` append only

```ts
import { exampleModule } from './tools/example';

export const appModules: AppModule[] = [
  // ...existing
  exampleModule,
];
```

## Using integrations

```python
from backend.paths import CONFIG_PATH
from backend.integrations.feishu_scraper.client import FeishuClient
from backend.integrations.feishu_scraper.settings import load_config
from backend.integrations.satori_scraper.config_manager import run_scrape_with_filters
```

## Folder checklist for a new tool named `report_export`

```text
backend/plugins/tools_report_export/__init__.py
backend/plugins/tools_report_export/manifest.py
backend/plugins/tools_report_export/routes.py
backend/plugins/tools_report_export/service.py
database/010_module_settings.sql   # or ensure_schema ALTER for xx_settings
frontend/src/features/report-export/ReportExportPage.tsx
frontend/src/features/report-export/ReportExportSettingsPage.tsx
frontend/src/modules/tools/reportExport.tsx
  # routes: tools/report-export + tools/report-export/settings
frontend/src/modules/registry.ts   # append only
backend/routes/resources.py        # list data/tools/report-export/...
backend/plugins/agent_orchestrator/executor.py  # invoke_tool branch
```

## Agent tools (required for operable modules)

If the platform Agent should call your API (default yes for tools/automations):

1. Add `agent_tools=[...]` in `manifest.py`.
2. Add a matching branch in `backend/plugins/agent_orchestrator/executor.py` → `invoke_tool`.
3. Prefer tool name prefixes like `assignment.*` / `native_allocation.*` / `auto_push.*` / `tools.*` so UI kind labels work.

## Module settings + resources + MySQL (required)

1. One `*_settings` singleton table; API returns masked secrets; empty/`********` does not overwrite.
2. Usage page must **not** embed credentials — link to `/.../settings`.
3. Persist **artifacts** under `data/<tools|automation>/<code>/...` and expose via Resources API.
4. Persist **config/state** in MySQL (`*_settings`, domain tables, or `pf_documents` via `platform_store`). Do not make `config.yaml` the runtime SoT for new features.
5. Agent: `manifest.agent_tools` + `executor.py`. Chat/run state → `ag_runs` (+ `messages_json`); event traces may stay under `data/agent_runs/*.events.jsonl`.

Details and merge checklist: `.cursor/skills/evadance-pitfalls/` and [docs/开发避坑与合并检查清单.md](../../../docs/开发避坑与合并检查清单.md).
