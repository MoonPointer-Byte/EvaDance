# EvaDance 平台 Agent 设计说明

> **引擎：LangGraph** · 产品形态对标 Cursor（闲聊 + 干活 + 缺能力提需求）  
> **入口：** 前端 `/agent` · API `/api/agent`  
> **状态：** 已落地可用（写飞书仍需人工确认）  
> **更新：** 2026-09-03

配套历史路线图见 [Agent开发计划-A到B.md](./Agent开发计划-A到B.md)（Step 1–6 已全部完成）。

---

## 1. 产品目标

| 能力 | 行为 |
|------|------|
| 闲聊 | 自然语言直接回复，不强行调工具 |
| 干活 | 自主选择平台已注册工具（自动化 / 数据工具 / 资源） |
| 追问 | `ask_user` → 状态 `awaiting_user` → UI「针对当前问题回复」专用输入框 |
| 缺能力 | `propose_requirement` 输出需求草案；**禁止假装有工具或编造成功** |
| 写飞书 | `risk=write` 暂停，等人确认后才真正写入 |
| 多轮会话 | 同 `run_id` 续聊；刷新后恢复上次打开的对话 |

### 1.1 设计原则

| 原则 | 说明 |
|------|------|
| 工具白名单 | 只能调用各插件 `manifest.agent_tools` 声明的工具 |
| 控制工具 ≠ 业务工具 | `ask_user` / `propose_requirement` 为控制通道；业务工具来自插件 |
| 写操作门禁 | 写工具返回 `needs_confirmation`，前端确认后才 `apply` |
| 插件自治 | 业务方在自己的 `manifest.py` 挂工具，编排器只聚合与调用 |
| 降级可用 | 未配置 `AGENT_LLM_API_KEY` 时回退规则计划，仍可确认后只读执行 |
| 可审计 / 可打断 | Run 落盘 + events；`stop` 在节点边界生效 |

---

## 2. 技术栈

### 2.1 后端

| 技术 | 用途 |
|------|------|
| Python 3 + FastAPI | HTTP、插件 Router |
| **LangGraph** (`StateGraph`) | Agent 状态图：`agent` ↔ `tools` |
| **langchain-core** | Message / StructuredTool |
| **langchain-openai** (`ChatOpenAI`) | OpenAI 兼容 Chat（DeepSeek 等） |
| Pydantic | 请求体校验 |
| python-dotenv / `project_env.py` | `.env` 加载（`override=True`） |
| 进程内调用 | Executor 直接调业务函数，不二次 HTTP |

依赖声明：`requirements.txt`（`langgraph` / `langchain-core` / `langchain-openai`）。

### 2.2 前端

| 技术 | 用途 |
|------|------|
| React 18 + TypeScript + Vite | Agent UI |
| React Router | `/agent`（`platformAgentModule`） |
| 自研布局 | 侧栏历史、多轮气泡、追问抽屉、轨迹/工具折叠、Markdown 轻渲染 |
| `sessionStorage` | `evadance.agent.activeRunId`：刷新恢复会话 |

### 2.3 LLM 与运行配置

| 变量 | 含义 | 默认 / 说明 |
|------|------|-------------|
| `AGENT_LLM_BASE_URL` | OpenAI 兼容 Base URL | `https://api.deepseek.com/v1` |
| `AGENT_LLM_API_KEY` | API Key | 有值才进真 LLM |
| `AGENT_LLM_MODEL` | 模型名 | `deepseek-chat` |
| `AGENT_REACT_MAX_STEPS` | 图迭代上限 | `12`（代码内可夹到 1–24） |
| `AGENT_REACT_TIMEOUT_SEC` | 历史配置项 | 现循环以图 `recursion_limit` 为主 |

模板：`.env.example` · 本地：`.env`（勿提交）。

---

## 3. 目录与文件地图

```
EvaDance/
├── .env / .env.example
├── project_env.py
├── requirements.txt                          # 含 langgraph / langchain-*
├── data/agent_runs/                          # Run 持久化（运行时）
│   ├── {run_id}.json
│   └── {run_id}.events.jsonl
│
├── docs/
│   ├── Agent设计说明.md                      # 本文（当前真相）
│   └── Agent开发计划-A到B.md                 # 历史 Step 路线（已完成）
│
├── backend/plugins/agent_orchestrator/       # Agent 编排插件
│   ├── manifest.py                           # 插件注册 + resources.* 工具
│   ├── routes.py                             # /api/agent/*
│   ├── lg_graph.py                           # ★ LangGraph 图与系统提示
│   ├── lg_tools.py                           # ★ 控制工具 + 平台 StructuredTool
│   ├── lg_runner.py                          # ★ 图执行 ↔ Run/轨迹/暂停/续聊
│   ├── react_loop.py                         # 兼容导出（转发到 lg_runner）
│   ├── planner.py                            # create_run / get_run / mock_plan
│   ├── executor.py                           # 工具进程内执行 + 写确认
│   ├── tools_catalog.py                      # 聚合全平台 agent_tools
│   ├── llm_client.py                         # LLM 配置读取
│   ├── llm_planner.py                        # 旧 Plan-JSON 规划器（降级/状态）
│   ├── audit.py / store.py                   # 落盘与 hydrate
│
├── backend/plugins/automation_assignment/    # assignment.* 工具声明
├── backend/plugins/tools_data/               # tools.*_scrape 工具声明
│
└── frontend/src/
    ├── modules/agent/platformAgent.tsx       # 路由挂载 /agent
    ├── api/client.ts                         # api.agent.*
    └── features/agent/
        ├── AgentPage.tsx                     # 主页面（对话 / 追问 / 抽屉）
        ├── AgentRichText.tsx                 # 轻量 Markdown（**粗体** 等）
        └── agent.css                         # 样式
```

---

## 4. LangGraph 拓扑与节点

### 4.1 图结构

```mermaid
flowchart LR
  START([START]) --> agent
  agent -->|有 tool_calls 且未超轮次| tools
  agent -->|纯文本 / 超轮次| END([END])
  tools -->|pause: 追问 / 需求 / 写确认| END
  tools -->|无 pause| agent
```

实现：`lg_graph.build_graph()`。

| 节点 | 文件位置 | 职责 |
|------|----------|------|
| `agent` | `lg_graph.py` → `agent_node` | 拼 System + 工具目录 → `ChatOpenAI.bind_tools` → 产出 AIMessage（可含 tool_calls） |
| `tools` | `lg_graph.py` → `tools_node` | 执行 StructuredTool；解析 `__control__` 设置 `pause` |
| 路由 `route_after_agent` | 同上 | 有 tool_calls → `tools`，否则 `end` |
| 路由 `route_after_tools` | 同上 | 有 `pause` 或超轮次 → `end`，否则回 `agent` |

### 4.2 图状态 `GraphState`

```text
messages   : Annotated[list[AnyMessage], add_messages]   # LangChain 消息
pause      : dict | None                                 # 暂停原因
iterations : int                                         # agent 调用次数
```

进程内另有 `_MSG_STORE[run_id]`（`lg_runner.py`）保存跨 turn 的 messages，供续聊。

### 4.3 控制工具 vs 平台工具

| 类型 | 名称 | 作用 | 暂停态 |
|------|------|------|--------|
| 控制 | `ask_user` | 追问 / 选择 | `pause.kind=clarify` → Run `awaiting_user` |
| 控制 | `propose_requirement` | 能力缺口需求草案 | `pause.kind=requirement` → `awaiting_user` |
| 平台 | `resources.*` / `assignment.*` / `tools.*` | 业务能力 | 写工具可 `needs_confirmation` |

控制载荷形如：`{"__control__": "ask_user", "question": "...", "options": [...]}`（`lg_tools._control_payload`）。

### 4.4 系统提示要点（`SYSTEM_PROMPT`）

1. 闲聊可直接自然语言结束  
2. 办事优先调已注册平台工具  
3. **等用户回答才能继续 → 必须 `ask_user`**（禁止纯文本提问后 finish）  
4. 做不到 → `propose_requirement`，禁止假装工具存在  
5. 写飞书可发起，但系统会暂停；勿声称已写入  
6. 用户说不要写飞书 → 禁止写回类工具  

兜底：若模型仍用纯文本追问，`lg_runner._looks_like_awaiting_question` 会把本轮提升为 `awaiting_user`（并尝试抠快捷选项）。

---

## 5. 运行时逻辑（lg_runner）

入口函数（经 `react_loop.py` 兼容导出）：

| 函数 | 用途 |
|------|------|
| `run_react_loop(run_id, resume=False)` | 编译图并 `invoke`；写轨迹 / 暂停 / 完成 |
| `reply_to_run(run_id, message)` | 用户回复追问 / 需求 / 或同会话继续 |
| `continue_chat(run_id, message)` | 同会话续聊（校验非 running / 非写确认中） |
| `request_stop(run_id)` | 置 `stop_requested`，节点边界打断 |

### 5.1 一轮执行流程

```mermaid
sequenceDiagram
  participant UI as AgentPage
  participant API as routes.py
  participant R as lg_runner
  participant G as LangGraph
  participant T as Platform Tools

  UI->>API: POST /plan {message}
  API->>R: create_run + run_react_loop
  R->>G: invoke(messages)
  alt 调工具
    G->>T: StructuredTool.invoke
    T-->>G: 结果 / needs_confirmation
  end
  alt pause ask/requirement
    R-->>API: status=awaiting_user + pending
  else pause write
    R-->>API: status=awaiting_confirmation
  else 纯文本结束
    R-->>API: status=succeeded + conversation
  end
  API-->>UI: public_run
```

### 5.2 Run.status 含义

| status | 含义 |
|--------|------|
| `planned` | 已创建，尚未跑图（少见） |
| `running` | 图执行中 |
| `awaiting_user` | 追问 / 需求 /（降级）计划待批准 |
| `awaiting_confirmation` | 写操作等人点确认 |
| `succeeded` | 本轮对话完成，可继续发消息续聊 |
| `failed` / `interrupted` | 失败或用户停止 |

### 5.3 `loop` 字段（前端主要消费）

| 字段 | 说明 |
|------|------|
| `engine` | 固定 `"langgraph"` |
| `conversation` | `[{role, content}, ...]` 多轮展示 |
| `trajectory` | 推理轨迹（thought / action / observation…） |
| `pending` | `{kind, question, options, requirement?}` |
| `final_answer` | 本轮最后助手文本 |
| `requirements` | 累计需求草案 |
| `iterations` / `max_steps` | 轮次 |

### 5.4 轨迹 action

| action | 含义 |
|--------|------|
| `call_tool` | 调了平台工具 |
| `ask_user` | 追问 |
| `propose_requirement` | 提需求 |
| `finish` | 自然语言结束本轮 |

---

## 6. HTTP API（`routes.py`，前缀 `/api/agent`）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/status` | LLM 是否配置、`engine=langgraph`、工具数 |
| GET | `/tools` | 白名单工具列表 |
| POST | `/plan` | 新建会话并跑图；可选 `run_id` 续聊 |
| GET | `/runs` | 历史列表 |
| GET | `/runs/{id}` | 单条详情 |
| DELETE | `/runs/{id}` | 删除 |
| POST | `/runs/{id}/loop` | 继续/恢复图 |
| POST | `/runs/{id}/reply` | 回复追问（`awaiting_user`） |
| POST | `/runs/{id}/message` | 同会话续聊（succeeded 等） |
| POST | `/runs/{id}/stop` | 请求停止 |
| POST | `/runs/{id}/confirm` | 确认写操作（可 `resume_loop`） |
| POST | `/runs/{id}/cancel` | 取消写操作 |
| POST | `/runs/{id}/execute` | 旧式按计划步骤执行（降级路径） |

`POST /plan` 请求体：

```json
{
  "message": "用户输入",
  "mode": "react",
  "auto_start": true,
  "run_id": null
}
```

响应统一包一层或直接 `public_run`（`plan` 为 `{ run }`；多数 run 接口直接返回 run 对象）。前端：`api.agent.*`（`client.ts`）。

---

## 7. 平台工具白名单（当前）

| 工具名 | risk | 插件 | 说明 |
|--------|------|------|------|
| `resources.automation_sessions` | read | agent_orchestrator | 自动化会话资源 |
| `resources.tools_files` | read | agent_orchestrator | 工具侧落盘文件 |
| `assignment.analyze` | read | automation_assignment | 优化师分配分析 |
| `assignment.preview_write` | read | automation_assignment | 预览写回内容 |
| `assignment.apply` | **write** | automation_assignment | 写回飞书（需确认） |
| `native_allocation.meta` | read | automation_native_allocation | 端原生分配配置/连通性 |
| `native_allocation.dry_run` | read | automation_native_allocation | 端原生只读预览（不写飞书） |
| `tools.bi_scrape` | read | tools_data | BI 抓取 |
| `tools.feishu_scrape` | read | tools_data | 飞书多维表抓取 |

扩展方式：在对应插件 `manifest.py` 的 `agent_tools` 增加声明；`tools_catalog.list_tools()` 自动聚合。LangChain 侧名称把 `.` 换成 `__`（`lg_tools.tool_to_lc_name`）。

---

## 8. 前端设计与交互

### 8.1 页面结构（`AgentPage.tsx`）

| 区域 | 行为 |
|------|------|
| 侧栏 | 新对话、最近对话、删除；点选后 `getRun` 刷新详情 |
| 落地页 | 无 `run` 时：「探索平台能力」+ 大输入框 |
| 对话区 | `loop.conversation` 多轮气泡；`AgentRichText` 渲染 Markdown |
| 追问卡片 | `awaiting_user` + `pending`：问题、快捷选项、「针对当前问题回复」输入框 |
| 底部 Dock | 普通续聊输入；等待回复时改为「去回复」提示 |
| 抽屉 | 「推理轨迹」「调用的工具」默认可收起；写确认/执行中自动展开工具抽屉 |
| 滚动 | 最新对话滚到视口约 **10%** 高度（偏上）；底部大留白便于定格 |

### 8.2 刷新恢复

- `sessionStorage['evadance.agent.activeRunId']`  
- 挂载时 `listRuns` 后按 ID `getRun` 恢复  
- 「新对话」/ 删除当前会话 → 清除该 key  

### 8.3 Markdown（`AgentRichText.tsx`）

支持：`**粗体**`、`*斜体*`、`` `代码` ``、`~~删除线~~`、代码块、换行。  
用于：对话气泡、追问文案、推理轨迹、工具结果摘要。

### 8.4 关键前端文件

| 文件 | 职责 |
|------|------|
| `AgentPage.tsx` | 状态机 UI、API 调用、滚动、会话恢复 |
| `AgentRichText.tsx` | 安全轻量 Markdown（无 HTML 注入） |
| `agent.css` | 布局、抽屉、追问卡、轨迹、滚动条 |
| `modules/agent/platformAgent.tsx` | 注册路由 `agent` |
| `api/client.ts` | `api.agent` 客户端 |

---

## 9. 数据持久化

| 路径 | 内容 |
|------|------|
| `data/agent_runs/{id}.json` | Run 快照（plan / loop / status…） |
| `data/agent_runs/{id}.events.jsonl` | 审计事件流 |
| 启动 hydrate | `store.py` → 内存 `_RUNS` |
| `_MSG_STORE` | 仅进程内；重启后续聊会从 `run.message` / conversation 重建 human 消息 |

---

## 10. 端到端用户旅程（示例）

1. 用户：「帮我跑今天的优化师分配」  
2. Agent → `ask_user`（策略：`optimizer_weight` / `revenue_share`）  
3. UI 弹出专用回复框 + 快捷按钮  
4. 用户点 `optimizer_weight` → `reply` → 图继续 → `assignment.analyze`  
5. 若还要写飞书 → `assignment.apply` 暂停 → 用户「确认写入」  
6. 若用户要「自动周报发群」而平台没有 → `propose_requirement` 出需求草案  

---

## 11. 本地运行与验收

```bash
# 后端（EvaDance 根目录）
.venv/bin/python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000

# 前端
cd frontend && npm run dev -- --host 0.0.0.0 --port 5173
```

打开 `http://127.0.0.1:5173/agent`。

**建议验收：**

1. `GET /api/agent/status` → `engine: langgraph`，`configured: true`  
2. 「你能帮我做什么？」→ 自然语言能力说明，不强行调工具  
3. 模糊任务 → 出现「针对当前问题回复」框  
4. 明确只读任务 → 轨迹出现 `call_tool`，工具抽屉有步骤  
5. 写飞书 → 必须点确认  
6. 不存在的能力 → 需求草案（`pending.kind=requirement`）  
7. 刷新页面 → 仍停留在上次对话（非空落地页）  
8. 回复中的 `**加粗**` 在对话与轨迹中均已渲染  

---

## 12. 扩展指南（给业务插件）

1. 在插件 `manifest.py` 增加 `agent_tools` 条目（name / description / risk / handler 路径等，遵循现有声明格式）。  
2. 确保 `executor.invoke_tool` 能路由到你的实现。  
3. 写操作返回 `needs_confirmation: true`，不要直接副作用。  
4. 重启后端后 `GET /api/agent/tools` 应能看到新工具；图内 system 目录会自动带上。  

---

## 13. 已知边界

| 点 | 说明 |
|----|------|
| `_MSG_STORE` 不跨进程 | 后端重启后图上下文靠 conversation / 新 human 续接 |
| 停止是协作式 | `stop` 在节点边界生效，非强杀 LLM HTTP |
| 旧 `llm_planner` | 仍服务 status / 无 Key 降级；主路径已是 LangGraph |
| `propose_plan` | 早期 ReAct 动作；现以自然语言计划 + 追问/执行替代，轨迹里偶发兼容展示 |

---

## 14. 文档索引

| 文档 | 角色 |
|------|------|
| **本文 `Agent设计说明.md`** | 当前架构与实现真相 |
| `Agent开发计划-A到B.md` | A→B 历史步骤（已全部 ✅） |
| `并行开发指南.md` | 多模块并行约定 |
| `README.md` | 仓库总览入口 |
