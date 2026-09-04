---
name: evadance-feature-plugin
description: >-
  Adds EvaDance platform features (tools, automation, agents) via backend
  plugins and frontend modules to minimize merge conflicts. Use when
  integrating a new tool or automation into EvaDance, editing
  backend/plugins, frontend/src/modules, catalog modules, or when the user
  mentions 并行开发, 插件, 工具, 自动化, or CONTRIBUTING.
---

# EvaDance Feature Plugin

Integrate new capabilities without editing shared shell files. Full human guide: [docs/并行开发指南.md](../../../docs/并行开发指南.md). Templates: [reference.md](reference.md).

## Hard rules

1. Project root is the `EvaDance/` repo root (contains `backend/`, `frontend/`, `start.sh`).
2. **Do not** change for new features: `backend/main.py`, `backend/routes/catalog.py`, `frontend/src/App.tsx`, or another owner's `manifest.py` / `modules/**` file.
3. **Do not** append new endpoints into `backend/routes/tools.py` for a new tool — create `backend/plugins/<id>/routes.py` instead.
4. Secrets stay in `.env` (via `project_env.py`); never commit `.env` or real `config.yaml` credentials.
5. Imports for scrapers: `backend.integrations.satori_scraper` / `backend.integrations.feishu_scraper`.

## Decision

| User wants | Backend package | Frontend module dir | `category` |
|------------|-----------------|---------------------|------------|
| 工具 / tool | `backend/plugins/tools_<name>/` | `frontend/src/modules/tools/` | `tools` |
| 自动化 / automation | `backend/plugins/automation_<name>/` | `frontend/src/modules/automation/` | `automation` |
| Agent | `backend/plugins/agent_<name>/` | `frontend/src/modules/agent/` | `agent` |
| Extend existing 优化师分配 | edit `backend/assignment_agent/` + `features/assignment/` | keep `automation/assignment` | — |

Pick a unique kebab `code` not in the reserved list in the human guide §10.

## Workflow (copy and track)

```
Progress:
- [ ] 1. Create backend plugin package + routes.py + manifest.py
- [ ] 2. Create frontend page under features/ (or pages/ if tiny)
- [ ] 3. Create modules/<area>/<camel>.tsx
- [ ] 4. Append one import + one array entry in modules/registry.ts
- [ ] 5. Add API client methods (prefer api/<name>.ts over huge client.ts edits)
- [ ] 6. Smoke-test catalog + route + API
```

### 1) Backend plugin

Create:

```text
backend/plugins/<tools|automation|agent>_<name>/
  __init__.py
  routes.py
  manifest.py
```

`manifest.py` must export `build_manifest() -> PluginManifest` with:

- `id`: same as package name
- `modules`: catalog cards (`code`, `name`, `description`, `category`, `status`, `icon`, `route_path`, `allowed`)
- `routers`: `RouterMount(router, prefix="/api/...", tags=[...])`
- optional `agent_tools`: tools the platform Agent may call (`name`, `description`, `risk`, `http`, `args_schema`)
  - **Also** wire `agent_orchestrator/executor.py` → `invoke_tool` (declaration alone is not enough). See `evadance-pitfalls`.

Registry auto-loads any package under `backend/plugins/*/manifest.py`. See [reference.md](reference.md) for full templates.

### 2–4) Frontend

- Implement UI in `frontend/src/features/<name>/`.
- Declare routes in `frontend/src/modules/<area>/<camelName>.tsx` (`AppModule`: `id`, `area`, `routes`).
- **Only append** to `frontend/src/modules/registry.ts` (import + `appModules` item).
- List shells `pages/ToolsPage.tsx` / `AutomationPage.tsx` already fetch `/api/catalog/modules?category=...` — no change needed if the card is registered.

### 5–6) Verify

```bash
# from EvaDance root
.venv/bin/python -c "from backend.plugins.registry import collect_modules; print([m['code'] for m in collect_modules()])"
curl -s 'http://127.0.0.1:8000/api/catalog/modules?category=tools'
# open http://127.0.0.1:5173/tools or /automation
```

## Do not touch (unless explicitly asked)

- `backend/plugins/registry.py` discovery logic
- `backend/integrations/**` unless the task is scraper/API client work
- Other plugins: `tools_data`, `automation_assignment`, `agent_assign`

## Reserved codes (do not reuse)

`bi-scraper`, `feishu-scraper`, `csv-viewer`, `assignment`, `native-allocation`, `scheduler`, `platform-agent`, `data-analysis`, `auto-push`

## Related

- Pitfalls / merge checklist (does not replace Hard rules above): `.cursor/skills/evadance-pitfalls/`
- Human doc: [docs/开发避坑与合并检查清单.md](../../../docs/开发避坑与合并检查清单.md)
