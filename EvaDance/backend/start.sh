#!/bin/bash
# 启动 EvaDance FastAPI 后端（项目根目录执行）
cd "$(dirname "$0")/../.."
source .venv/bin/activate 2>/dev/null || true
uvicorn EvaDance.backend.main:app --reload --host 0.0.0.0 --port 8000
