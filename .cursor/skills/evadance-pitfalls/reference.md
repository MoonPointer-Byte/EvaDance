# EvaDance 避坑参考（给 AI / 开发者）

## Agent 工具声明模板

```python
# backend/plugins/automation_<name>/manifest.py
agent_tools=[
    {
        "name": "native_allocation.meta",  # 点分命名；自动化用业务前缀
        "description": "……（写清与 assignment.* 的区别）",
        "risk": "read",  # read | write | destructive
        "http": {"method": "GET", "path": "/api/automation/.../meta"},
        "args_schema": {"type": "object", "properties": {}},
    },
]
```

```python
# backend/plugins/agent_orchestrator/executor.py — 必须增加分支
if name == "native_allocation.meta":
    raw = _call_route(native_allocation_meta)
    return _summarize_...(raw)
```

## 环境变量分区示例（摘要）

```bash
# 共用登录
SATORI_BASE_URL=...
SATORI_EMAIL=...
SATORI_PASSWORD=...

# 优化师飞书（表格在 config.yaml）
FEISHU_APP_ID=...
FEISHU_APP_SECRET=...

# 端原生（独立）
NATIVE_SATORI_DASHBOARD_URL=...
NATIVE_FEISHU_APP_ID=...
NATIVE_FEISHU_APP_SECRET=...
NATIVE_FEISHU_BITABLE_URL=...
```

## 分类逻辑应对齐的两处

- `frontend/src/features/agent/AgentPage.tsx` → `annotateTool`
- `backend/plugins/agent_orchestrator/planner.py` → `make_step`

规则摘要：

- 自动化：`assignment.` / `native_allocation.` / `auto_push.` / `scheduler.` / `plugin.startsWith('automation_')`
- 工具：`tools.` / `data_analysis.` / `csv_viewer.` / `plugin.startsWith('tools_')`
- 资源：`resources.` / `agent_orchestrator` / `platform`

## 存储分层

```text
MySQL     → *_settings / pf_documents / ag_runs(+messages) / jobs / 业务表
data/     → 运行产物、CSV 缓存、*.events.jsonl
.env      → AGENT_LLM_API_KEY、MYSQL_*（永不入 DB）
config.yaml → 仅 migrate 种子，非运行时 SoT
```

```python
from backend.services.platform_store import get_document, save_document
```

## 直连 Session

```python
from backend.integrations.direct_session import direct_session
session = direct_session()  # 默认不走 HTTP(S)_PROXY
```

## 沙箱外启动后端

```bash
cd EvaDance
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
.venv/bin/python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```
