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
