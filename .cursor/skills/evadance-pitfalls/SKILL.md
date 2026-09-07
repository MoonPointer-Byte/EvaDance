---
name: evadance-pitfalls
description: >-
  EvaDance merge/dev pitfalls: Agent tool wiring, MySQL vs data/ vs .env,
  NATIVE_* vs shared env, Cursor sandbox proxy/DNS, tool kind labels,
  TS/Python mixups. Use when adding agent_tools, editing .env for native
  allocation, Satori/Feishu ProxyError or NameResolutionError, Agent UI
  kind「其它能力」, storage choices (platform_store / config.yaml), or merging
  automation plugins. Complements evadance-feature-plugin; does not replace
  并行开发指南 hard rules.
---

# EvaDance 避坑与 Agent 挂接

**不改变**既有并行开发准则（`docs/并行开发指南.md`、`evadance-feature-plugin`）。本 Skill 只补充近期踩坑与合并检查项。

人类可读全文：[docs/开发避坑与合并检查清单.md](../../../docs/开发避坑与合并检查清单.md)  
平台 Agent 设计：[docs/Agent设计说明.md](../../../docs/Agent设计说明.md)

## 何时必读

- 给 Agent 增加可调用工具（`manifest.agent_tools`）
- 决定配置写 MySQL / `data/` / `.env` / `config.yaml`
- 端原生分配 / 第二套飞书或仪表盘凭证
- 出现 `ProxyError` / `NameResolutionError` 访问 Satori、飞书
- Agent 工具步骤标成「其它能力」
- 前端报 `Missing semicolon` 且代码里出现 `def `

## 硬性避坑（合并前自检）

### 0) 新模块四件套未齐 = 未完成

操作界面 + 独立模块配置页 + 资源中心落盘/列表 + Agent（`agent_tools` **且** `executor.invoke_tool`）。详见 `evadance-feature-plugin` 与 `docs/并行开发指南.md` §3。

### 0b) 存储分层：别把业务再写回 yaml

| 落点 | 用途 |
|------|------|
| MySQL | 配置/状态（`*_settings`、业务表、`pf_documents`、`ag_runs`+消息） |
| `data/` | 产物与 `*.events.jsonl` 轨迹 |
| `.env` | `AGENT_LLM_API_KEY`、`MYSQL_*`（永不入 DB） |
| `config.yaml` | 仅种子；新功能勿当运行时 SoT |

通用 JSON 文档用 `backend/services/platform_store.py` + `database/011_platform_store.sql`。

### 1) 环境变量：业务线隔离，禁止覆盖

| 用途 | 变量 | 禁止事项 |
|------|------|----------|
| 优化师分配登录 | `SATORI_BASE_URL` / `EMAIL` / `PASSWORD` | — |
| 优化师仪表盘 | 优先 MySQL / 迁移后的文档；种子可在 `config.yaml` → `dashboard_url` | **不要**写全局 `SATORI_DASHBOARD_URL` 盖掉它 |
| 优化师飞书 | `FEISHU_APP_ID` / `FEISHU_APP_SECRET`；表格种子在 yaml → `feishu.bitable_url` | **不要**用 `FEISHU_BITABLE_URL` 覆盖优化师表 |
| 端原生 | `NATIVE_SATORI_DASHBOARD_URL`、`NATIVE_FEISHU_APP_ID` / `SECRET` / `BITABLE_URL` | 勿把端原生凭证写进无前缀的 `FEISHU_*` |

`project_env.apply_env_overrides` 会用无前缀变量覆盖 yaml 种子。端原生走 `NATIVE_*`，由插件自己读。模块凭证优先 `*_settings` 脱敏 API。

改 `.env` 后必须**重启后端进程**（`load_dotenv` 有一次性加载标志）。

### 2) 挂 Agent 工具：声明 + 执行 缺一不可

仅写 `manifest.agent_tools` **不够**：

1. `manifest.agent_tools`：`name` / `description` / `risk` / `http` / `args_schema`
2. `backend/plugins/agent_orchestrator/executor.py` → `invoke_tool` 增加分支（进程内调路由）
3. 写操作 `risk=write|destructive` → 返回 `needs_confirmation`，禁止静默写飞书
4. 验收：`GET /api/agent/tools` 能看到新 `name`；Agent 对话能真正调通

命名建议（须能被 `annotateTool` / `make_step` 识别）：

| 前缀 / 规则 | UI 标签 |
|-------------|---------|
| `assignment.*` / `native_allocation.*` / `auto_push.*` / `scheduler.*` / `plugin` 以 `automation_` 开头 | 自动化流程 |
| `tools.*` / `data_analysis.*` / `csv_viewer.*` / `plugin` 以 `tools_` 开头 | 数据工具 |
| `resources.*` | 平台资源 |

会话消息在 `ag_runs.messages_json`；事件轨迹可仍落 `data/agent_runs/`。

### 3) UI 能力标签：前缀 / 插件 id

`AgentPage.annotateTool` 与 `planner.make_step` 按上表分类。新工具若前缀不在表内且 plugin id 也不匹配 `tools_`/`automation_`，会显示「其它能力」——必须同步改分类逻辑或改名。

`pluginLabel` 人类可读名：为新插件在 `annotateTool` 补一条映射。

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
- [ ] 业务配置在 MySQL；产物只在 data/；未把新功能 SoT 写回 config.yaml
- [ ] 未改他人 manifest / 未往 tools.py 塞新接口
- [ ] registry.ts 仅追加
- [ ] 四件套齐：操作页 + settings + resources + agent_tools/executor
- [ ] 新自动化若要给 Agent 用：agent_tools + executor 分支都有
- [ ] 工具名前缀 / tools_|automation_ 插件 id 能被 annotateTool 识别
- [ ] 第二套飞书/仪表盘用 NATIVE_*（或业务专用前缀），未覆盖优化师 FEISHU_*
- [ ] 本地在沙箱外验证过 Satori/飞书连通（或说明无需外网）
- [ ] TS 文件无 def；Python 无 JSX
```

## 与现有 Skill 关系

| Skill / 文档 | 职责 |
|--------------|------|
| `evadance-feature-plugin` | 怎么加插件、目录约定（准则） |
| **本 Skill** | 加完之后易踩的坑与 Agent 挂接细节 |
| `docs/并行开发指南.md` | 人类准则全文（勿改其硬规则意图） |
| `docs/Agent设计说明.md` | LangGraph 架构真相 |
