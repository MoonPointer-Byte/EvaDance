#!/bin/bash
# 仅启动 FastAPI 后端（在 EvaDance 根目录执行）
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
source .venv/bin/activate 2>/dev/null || true
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
