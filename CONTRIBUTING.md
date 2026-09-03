# EvaDance 协作入口

详细步骤、目录地图、命名规范与冲突规避见：

**[docs/并行开发指南.md](./docs/并行开发指南.md)**

给 AI Agent 用的项目 Skill：

**[.cursor/skills/evadance-feature-plugin/SKILL.md](./.cursor/skills/evadance-feature-plugin/SKILL.md)**

## 30 秒原则

1. 新功能 = 自己的 `backend/plugins/<area>_<name>/` + 自己的 `frontend/src/modules/<area>/`
2. 前端 `modules/registry.ts` **只追加一行**
3. 不要改 `backend/main.py`、`backend/routes/catalog.py`、`frontend/src/App.tsx` 来挂业务
4. 新工具 API 写在自己的 `plugins/.../routes.py`，不要往 `backend/routes/tools.py` 堆
5. 密钥只放 `.env`，不要提交 `config.yaml` 里的账号

## 本地启动

```bash
./start.sh
# http://127.0.0.1:5173  ·  http://127.0.0.1:8000/docs
```
