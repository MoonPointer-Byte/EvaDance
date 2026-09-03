---
name: evadance-pitfalls
description: >-
  EvaDance merge/dev pitfalls: Agent tool wiring, NATIVE_* vs shared env,
  Cursor sandbox proxy/DNS, tool kind labels, TS/Python mixups. Use when
  adding agent_tools, editing .env for native allocation, Satori/Feishu
  ProxyError or NameResolutionError, Agent UI kind「其它能力」, or merging
  automation plugins. Complements evadance-feature-plugin; does not replace
  并行开发指南 hard rules.
---

# EvaDance 避坑与 Agent 挂接

**不改变**既有并行开发准则（`docs/并行开发指南.md`、`evadance-feature-plugin`）。本 Skill 只补充近期踩坑与合并检查项。

人类可读全文：[docs/开发避坑与合并检查清单.md](../../../docs/开发避坑与合并检查清单.md)  
平台 Agent 设计：[docs/Agent设计说明.md](../../../docs/Agent设计说明.md)

## 何时必读

- 给 Agent 增加可调用工具（`manifest.agent_tools`）
- 端原生分配 / 第二套飞书或仪表盘凭证
- 出现 `ProxyError` / `NameResolutionError` 访问 Satori、飞书
- Agent 工具步骤标成「其它能力」
- 前端报 `Missing semicolon` 且代码里出现 `def `

## 硬性避坑（合并前自检）

### 1) 环境变量：业务线隔离，禁止覆盖

| 用途 | 变量 | 禁止事项 |
|------|------|----------|
| 优化师分配登录 | `SATORI_BASE_URL` / `EMAIL` / `PASSWORD` | — |
| 优化师仪表盘 | `config.yaml` → `dashboard_url` | **不要**写全局 `SATORI_DASHBOARD_URL` 盖掉它 |
| 优化师飞书 | `FEISHU_APP_ID` / `FEISHU_APP_SECRET`；表格在 `config.yaml` → `feishu.bitable_url` | **不要**用 `FEISHU_BITABLE_URL` 覆盖优化师表 |
| 端原生 | `NATIVE_SATORI_DASHBOARD_URL`、`NATIVE_FEISHU_APP_ID` / `SECRET` / `BITABLE_URL` | 勿把端原生凭证写进无前缀的 `FEISHU_*` |

`project_env.apply_env_overrides` 会用无前缀变量覆盖 `config.yaml`。端原生走 `NATIVE_*`，由插件自己读。

改 `.env` 后必须**重启后端进程**（`load_dotenv` 有一次性加载标志）。

### 2) 挂 Agent 工具：声明 + 执行 缺一不可

仅写 `manifest.agent_tools` **不够**：

1. `manifest.agent_tools`：`name` / `description` / `risk` / `http` / `args_schema`
2. `backend/plugins/agent_orchestrator/executor.py` → `invoke_tool` 增加分支（进程内调路由）
3. 写操作 `risk=write|destructive` → 返回 `needs_confirmation`，禁止静默写飞书
4. 验收：`GET /api/agent/tools` 能看到新 `name`；Agent 对话能真正调通

命名建议：

- 自动化：`assignment.*`、`native_allocation.*`（插件 id 用 `automation_*`）
- 数据工具：`tools.*`
- 资源：`resources.*`

### 3) UI 能力标签：前缀 / 插件 id

`AgentPage.annotateTool` 与 `planner.make_step` 按前缀分类：

- `assignment.*` / `native_allocation.*` / `plugin` 以 `automation_` 开头 → **自动化流程**
- `tools.*` → **数据工具**
- `resources.*` → **平台资源**
- 否则 → **其它能力**

新自动化工具若用了非上述前缀，必须同步改分类逻辑，否则会显示「其它能力」。

### 4) 网络：直连 + 勿在沙箱跑后端

- Satori / 飞书客户端用 `backend.integrations.direct_session.direct_session()`（默认忽略系统代理）。
- Cursor 沙箱里跑 uvicorn 会出现：代理 `403` 或 `NameResolutionError`。
- **本地联调**：在终端或 `required_permissions: ["all"]` 下启动后端；`./start.sh` 亦可。
- 确需代理时再设 `EVA_USE_SYSTEM_PROXY=1`。

### 5) 语言边界

- `frontend/**/*.tsx|ts`：只用 `function` / `const`，**禁止** Python `def`。
- `backend/**/*.py`：不要粘贴 TS 语法。
- 改前后端相邻文件时，粘贴前确认扩展名。

## 合并检查清单（复制到 PR）

```
- [ ] 未提交 .env / 真实 config.yaml / data/
- [ ] 未改他人 manifest / 未往 tools.py 塞新接口
- [ ] registry.ts 仅追加
- [ ] 新自动化若要给 Agent 用：agent_tools + executor 分支都有
- [ ] 第二套飞书/仪表盘用 NATIVE_*（或业务专用前缀），未覆盖优化师 FEISHU_* / config.yaml
- [ ] 工具名前缀能被 annotateTool 识别为正确 kind
- [ ] 本地在沙箱外验证过 Satori/飞书连通（或说明无需外网）
- [ ] TS 文件无 def；Python 无 JSX
```

## 与现有 Skill 关系

| Skill / 文档 | 职责 |
|--------------|------|
| `evadance-feature-plugin` | 怎么加插件、目录约定（准则） |
| **本 Skill** | 加完之后易踩的坑与 Agent 挂接细节 |
| `docs/并行开发指南.md` | 人类准则全文（勿改其硬规则） |
| `docs/Agent设计说明.md` | LangGraph 架构真相 |
