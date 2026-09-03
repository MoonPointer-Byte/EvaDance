# EvaDance

优化师分配与 BI / 飞书数据集成平台（FastAPI + React）。

## 快速开始

```bash
# 1. 隐私配置
cp .env.example .env
# 编辑 .env，填写 Satori BI 账号与飞书 app_id / app_secret

cp config.yaml.example config.yaml
# 按需修改业务配置（仪表盘地址、分组、映射等）

# 2. Python 依赖
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. 前端
cd EvaDance/frontend && npm install && cd ../..

# 4. 启动
./EvaDance/start.sh
# 前端 http://localhost:5173  后端 http://localhost:8000
```

## 配置说明

| 文件 | 是否提交 | 用途 |
|------|----------|------|
| `.env` | 否 | BI 账号、飞书应用凭证 |
| `config.yaml` | 否 | 本地业务配置 |
| `.env.example` | 是 | 环境变量模板 |
| `config.yaml.example` | 是 | 业务配置模板 |

敏感字段由 `project_env.py` 在加载配置时从环境变量覆盖，不会写回 `config.yaml`。
