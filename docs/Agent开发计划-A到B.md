# EvaDance Agent 开发计划（A → B）

> **状态：Step 1–6 全部完成。**  
> **当前引擎：LangGraph**（Cursor 式闲聊 + 干活 + 缺能力提需求）。  
> 实现细节与文件地图请以 [Agent设计说明.md](./Agent设计说明.md) 为准（2026-09-03 更新）。

目标终态（方案 B）：多步自动推理与循环调工具。  
实施路径：先做方案 A（计划 + 受控执行），再升级到 B，现已重建为 LangGraph 统一 Agent。

---

## 总路线

```
Step 1  骨架：插件 / API / 对话+计划 UI（Mock 规划）✅
Step 2  只读工具接通：资源列表、分配 analyze/preview、抓取 ✅
Step 3  写操作确认流：写回飞书等需用户 Confirm ✅
Step 4  接入真实 LLM Planner（仍只输出 Plan JSON）✅
Step 5  插件声明 agent_tools（并行扩展）✅
Step 6  方案 B：自研 ReAct → 统一 Agent → **LangGraph 重建** ✅
         + 多轮 conversation UI / 追问专用输入框 / 需求草案
         + 轨迹·工具抽屉 / Markdown / 刷新恢复会话 ✅
```

---

## Step 1 — 骨架 ✅

**交付**

| 项 | 路径 |
|----|------|
| 后端插件 | `backend/plugins/agent_orchestrator/` |
| API | `/api/agent/tools`、`/api/agent/plan`、`/api/agent/runs/{id}` |
| 前端 | `frontend/src/features/agent/AgentPage.tsx`，入口 `/agent` |
| 配置 | `.env.example` 增加 LLM 占位 |

**行为：** 用户输入 → 结构化计划（Mock / LLM）→ 步骤列表。

---

## Step 2 — 只读执行 ✅

- Executor：`executor.py`，进程内调用现有路由  
- 只读：`resources.*`、`assignment.analyze` / `preview_write`、`tools.*_scrape`  
- 写操作 `assignment.apply`：需确认（Step 3）  

---

## Step 3 — 写操作确认 ✅

- `awaiting_confirmation` + `POST .../confirm` / `cancel`  
- 审计：`data/agent_runs/{run_id}.json` + `.events.jsonl`  

---

## Step 4 — 真 LLM Planner ✅

- `.env`：`AGENT_LLM_*`  
- `llm_planner.py`：OpenAI 兼容 JSON 规划（现主要用于降级 / status）  
- 失败或未配置 → `mock_rules`  

---

## Step 5 — 插件化 `agent_tools` ✅

- `PluginManifest.agent_tools` + `tools_catalog.list_tools()`  
- 已声明：`automation_assignment` / `tools_data` / `agent_orchestrator(resources)`  
- 对话持久化 + `DELETE /api/agent/runs/{id}`  

---

## Step 6 — 方案 B → LangGraph 统一 Agent ✅

| 阶段 | 内容 |
|------|------|
| 6a 自研 ReAct | 早期 `react_loop` 状态机（ask / plan / tool / finish） |
| 6b 统一 UI | 取消三模式；追问卡片 + 快捷选项 |
| **6c LangGraph（当前）** | `lg_graph` / `lg_tools` / `lg_runner`；`react_loop` 仅兼容导出 |
| 6d 产品体验 | 多轮气泡、`propose_requirement`、专用回复框、抽屉、Markdown、刷新恢复 |

**关键文件**

| 文件 | 职责 |
|------|------|
| `lg_graph.py` | StateGraph：`agent` / `tools` |
| `lg_tools.py` | `ask_user` / `propose_requirement` + 平台 StructuredTool |
| `lg_runner.py` | Run 持久化、轨迹、暂停、续聊 |
| `routes.py` | `/plan`、`/message`、`/reply`、`/confirm`… |
| `AgentPage.tsx` | 对话 UI |
| `AgentRichText.tsx` | Markdown |
| `docs/Agent设计说明.md` | **完整设计文档** |

**验收（终态）**

1. `/api/agent/status` → `engine: langgraph`  
2. 可闲聊、可调白名单工具、可追问、可提需求  
3. 写飞书必须确认  
4. 刷新后仍打开上次对话  

---

## 决策已锁定

| 项 | 选择 |
|----|------|
| 终态 | 方案 B（现为 LangGraph） |
| 实施 | 先 A 后 B（已完成） |
| 入口 | 统一 `/agent` |
| 文档真相源 | `docs/Agent设计说明.md` |

---

## 协作注意

- 新 Agent 逻辑放在 `agent_orchestrator` / `features/agent`  
- 业务能力在各插件 `manifest.agent_tools` 声明，勿在编排器硬编码业务  
- 扩展步骤与 API 表见设计说明第 6、7、12 节  
