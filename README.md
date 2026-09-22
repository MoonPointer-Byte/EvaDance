# EvaDance

优化师分配与 BI / 飞书数据集成平台（FastAPI + React）。

本目录即为项目根目录。

## 快速开始

```bash
# 1. 隐私配置
cp .env.example .env
# 编辑 .env，填写 Satori BI 账号与飞书 app_id / app_secret
# 同时设置 EVA_ADMIN_PASSWORD（至少 12 位），首次启动会创建管理员账号

cp config.yaml.example config.yaml
# 按需修改业务配置（仪表盘地址、分组、映射等）

# 2. Python 依赖
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. 前端
cd frontend && npm install && cd ..

# 4. 启动
./start.sh
# 前端 http://localhost:5173  后端 http://localhost:8000
```

局域网多人（每人本机跑应用、数据库在管理员电脑）：见 [docs/局域网每人本机运行.md](./docs/局域网每人本机运行.md)。项目根目录有可双击的 `.command`：`「管理员」准备局域网数据库`、`「同事」一键安装`、`「同事」启动EvaDance`。

首次启动后，在登录页选择“管理员登录”，进入仅包含“用户权限管理”和“规则库管理”的管理员后台；普通用户从“用户登录”页注册，由管理员按工具、自动化、短剧管理、智能助手、资源五类授予业务权限。HTTPS 部署需设置 `EVA_COOKIE_SECURE=1`。详细设计见 [权限管理系统设计](./docs/权限管理系统设计.md)。

## 生产账号数据与多设备登录

账号、密码哈希、会话、用户等级、模块授权、权限申请与审批记录均由后端写入 MySQL，前端不使用 `localStorage` 保存这些业务数据。不同电脑只要访问同一套 EvaDance 服务，就会读取同一套账号数据。

生产部署必须设置 `EVA_ENV=production`，并显式配置共享 MySQL 的 `MYSQL_DSN`（推荐托管数据库）或完整的 `MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_USER`、`MYSQL_PASSWORD`、`MYSQL_DATABASE`。多个后端实例必须使用同一个数据库，且 HTTPS 环境设置 `EVA_COOKIE_SECURE=1`；配置缺失时服务会失败关闭，禁止回退到开发默认数据库。

管理员初始密码仅用于首次创建账号。管理员在个人中心修改密码后，普通重启不会用 `.env` 覆盖新密码；只有紧急重置时，才可在单次启动中临时设置 `EVA_ADMIN_RESET_PASSWORD=1`，完成后应立即恢复为 `0`。

## 目录结构

```
EvaDance/
  backend/
    integrations/     # BI / 飞书等数据接入
    plugins/          # 业务插件（多人各改各的 manifest）
    routes/           # 平台壳 API
    assignment_agent/ # 分配引擎
  frontend/           # React + Vite
  database/           # SQL 草案
  data/               # 本地运行数据（不入库）
  .env                # 密钥（不入库）
  config.yaml         # 本地业务配置（不入库）
```

多人并行开发约定见 [CONTRIBUTING.md](./CONTRIBUTING.md) 与详细指南 [docs/并行开发指南.md](./docs/并行开发指南.md)。  
平台 Agent（LangGraph）：设计与实现见 [docs/Agent设计说明.md](./docs/Agent设计说明.md)；历史 A→B 路线见 [docs/Agent开发计划-A到B.md](./docs/Agent开发计划-A到B.md)。  
联调避坑与合并补充检查：[docs/开发避坑与合并检查清单.md](./docs/开发避坑与合并检查清单.md)。  
数据分析入库与飞书自动推送：[docs/数据分析与自动推送.md](./docs/数据分析与自动推送.md)。  
AI 开发请加载：`.cursor/skills/evadance-feature-plugin/`（加插件准则）与 `.cursor/skills/evadance-pitfalls/`（避坑补充）。

## 配置说明

| 文件 | 是否提交 | 用途 |
|------|----------|------|
| `.env` | 否 | BI 账号、飞书应用凭证 |
| `config.yaml` | 否 | 本地业务配置 |
| `.env.example` | 是 | 环境变量模板 |
| `config.yaml.example` | 是 | 业务配置模板 |

敏感字段由 `project_env.py` 在加载配置时从环境变量覆盖。
