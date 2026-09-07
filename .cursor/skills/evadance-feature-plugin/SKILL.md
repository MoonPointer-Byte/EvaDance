---
name: evadance-feature-plugin
description: >-
  Adds EvaDance platform features (tools, automation, agents) via backend
  plugins and frontend modules to minimize merge conflicts. Use when
  integrating a new tool or automation into EvaDance, editing
  backend/plugins, frontend/src/modules, catalog modules, resources,
  module settings pages, or when the user mentions 并行开发, 插件, 工具,
  自动化, 模块配置, 资源中心, or CONTRIBUTING.
---

# EvaDance Feature Plugin

Integrate new capabilities without editing shared shell files. Full human guide: [docs/并行开发指南.md](../../../docs/并行开发指南.md). Templates: [reference.md](reference.md).

## Hard rules

1. Project root is the `EvaDance/` repo root (contains `backend/`, `frontend/`, `start.sh`).
2. **Do not** change for new features: `backend/main.py`, `backend/routes/catalog.py`, `frontend/src/App.tsx`, or another owner's `manifest.py` / `modules/**` file. (Platform lifespan hooks only when the change is truly platform-wide.)
3. **Do not** append new endpoints into `backend/routes/tools.py` for a new tool — create `backend/plugins/<id>/routes.py` instead.
4. **Storage split (hard):**
   - **MySQL**: business config/state (module `*_settings`, rules, sources, cron jobs, Agent runs + chat messages via `ag_runs` / `pf_documents`, etc.)
   - **`data/` only**: run/sync/push/CSV preview **artifacts** and Agent `*.events.jsonl` traces
   - **`.env` only**: `AGENT_LLM_API_KEY`, `MYSQL_*` (never DB). Other secrets may live in masked `*_settings` tables.
   - `config.yaml` is a **seed/bootstrap** for first migrate into MySQL — do not treat it as the runtime source of truth for new features.
5. Imports for scrapers: `backend.integrations.satori_scraper` / `backend.integrations.feishu_scraper`.
6. **Every new tool/automation must ship all four surfaces below** (in addition to plugin + catalog). Incomplete features are not merge-ready.
7. Catalog card icons are **by category** (tools / automation / agent / resources) via `CategoryIcon` — do not invent per-module colored emoji icons.

## Mandatory deliverables (new module)

A new `tools_*` / `automation_*` module is incomplete until **all** of these exist:

| # | Surface | What to ship |
|---|---------|--------------|
| A | **操作界面** | Usage page under `features/<name>/` + route in `modules/<area>/` (rules, run, preview — **no** credentials mixed in) |
| B | **模块配置页** | Independent settings route e.g. `/tools/<code>/settings` or `/automation/<code>/settings`; credentials / defaults via `*_settings` table + masked GET/PATCH; link from usage page title area (“模块配置”) |
| C | **资源中心** | Persist run/sync/push artifacts under `data/<tools\|automation>/<code>/...`; enumerate in `backend/routes/resources.py` (and UI lists if needed) |
| D | **Agent 可调用** | `manifest.agent_tools` **and** matching branch in `agent_orchestrator/executor.py` → `invoke_tool` (declaration alone is not enough). Write ops `risk=write` need confirmation |

Reuse shared helpers:

- Settings / secrets: `backend/services/module_settings.py`, `cred_settings_store.py`, `database/010_module_settings.sql`
- Generic business JSON docs: `backend/services/platform_store.py`, `database/011_platform_store.sql` (`pf_documents`)
- Cron UI: `frontend/src/components/SchedulePicker.tsx`
- Category icons: `frontend/src/components/CategoryIcon.tsx`
- Job scheduler: `backend/services/job_scheduler.py` (APScheduler; definitions still persist in MySQL)

## Decision

| User wants | Backend package | Frontend module dir | `category` |
|------------|-----------------|---------------------|------------|
| 工具 / tool | `backend/plugins/tools_<name>/` | `frontend/src/modules/tools/` | `tools` |
| 自动化 / automation | `backend/plugins/automation_<name>/` | `frontend/src/modules/automation/` | `automation` |
| Agent | `backend/plugins/agent_<name>/` | `frontend/src/modules/agent/` | `agent` |
| Extend existing 优化师分配 | edit `backend/assignment_agent/` + `features/assignment/` | keep `automation/assignment` | — |

Pick a unique kebab `code` not in the reserved list in the human guide §10.

Catalog `status`: `ready`（稳定）| `beta` | `new` | `test`（测试）.

## Workflow (copy and track)

```
Progress:
- [ ] 1. Backend plugin package + routes.py + manifest.py (+ catalog card)
- [ ] 2. Module settings table / ensure + GET/PATCH /settings (masked secrets)
- [ ] 3. Business state in MySQL (not config.yaml as SoT); artifacts only under data/
- [ ] 4. Usage page (操作界面) under features/ — business only
- [ ] 5. Settings page (模块配置) + route `.../settings` + title-area link
- [ ] 6. modules/<area>/<camel>.tsx routes for both pages
- [ ] 7. Append one import + one array entry in modules/registry.ts
- [ ] 8. API client (prefer api/<name>.ts)
- [ ] 9. Resource artifacts under data/... + resources.py listing
- [ ] 10. agent_tools in manifest + executor.invoke_tool branch
- [ ] 11. Smoke-test catalog + usage + settings + resources + Agent tool list
```

### 1) Backend plugin

Create:

```text
backend/plugins/<tools|automation|agent>_<name>/
  __init__.py
  routes.py
  manifest.py
  service.py   # optional but preferred for settings / artifacts
```

`manifest.py` must export `build_manifest() -> PluginManifest` with:

- `id`: same as package name
- `modules`: catalog cards (`code`, `name`, `description`, `category`, `status`, `icon`, `route_path`, `allowed`)
- `routers`: `RouterMount(router, prefix="/api/...", tags=[...])`
- **`agent_tools`**: required for tools/automations the Agent should operate (`name`, `description`, `risk`, `http`, `args_schema`)
  - **Also** wire `agent_orchestrator/executor.py` → `invoke_tool`

Registry auto-loads any package under `backend/plugins/*/manifest.py`. See [reference.md](reference.md).

### 2–5) Frontend (操作 + 配置)

- **Usage UI** in `frontend/src/features/<name>/XxxPage.tsx` — run/preview/rules only.
- **Settings UI** in `XxxSettingsPage.tsx` (or shared `ModuleSettingsLayout`) — credentials & defaults only.
- Routes in `frontend/src/modules/<area>/<camelName>.tsx`:
  - `path: '<area>/<code>'` → usage
  - `path: '<area>/<code>/settings'` → settings
- Put “模块配置” next to the page **title** (text link), not mixed into status pill clusters or primary action toolbars.
- **Only append** to `frontend/src/modules/registry.ts`.

### 6–10) Resources + Agent

- Write artifacts on successful/meaningful runs to `data/...` via `module_data_dir` / `write_json`.
- Extend `backend/routes/resources.py` so the Resources area can browse them.
- Agent: `manifest.agent_tools` + `executor.py`. Details: `evadance-pitfalls`.

### 11) Verify

```bash
# from EvaDance root
.venv/bin/python -c "from backend.plugins.registry import collect_modules; print([m['code'] for m in collect_modules()])"
curl -s 'http://127.0.0.1:8000/api/catalog/modules?category=tools'
curl -s 'http://127.0.0.1:8000/api/agent/tools'
# open usage + /settings + Resources + Agent smoke call
```

## Do not touch (unless explicitly asked)

- `backend/plugins/registry.py` discovery logic
- `backend/integrations/**` unless the task is scraper/API client work
- Other plugins' `manifest.py` / `modules/**` files

## Reserved codes (do not reuse)

`bi-scraper`, `feishu-scraper`, `csv-viewer`, `subtitle-extract`, `data-analysis`, `assignment`, `native-allocation`, `auto-push`, `scheduler`, `platform-agent`

## Related

- Pitfalls / merge checklist: `.cursor/skills/evadance-pitfalls/`
- Human doc: [docs/开发避坑与合并检查清单.md](../../../docs/开发避坑与合并检查清单.md)
- Settings + resources + MySQL rules: [docs/并行开发指南.md](../../../docs/并行开发指南.md) §3 / §8
