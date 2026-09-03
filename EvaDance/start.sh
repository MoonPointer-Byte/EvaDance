#!/bin/bash
# 同时启动 EvaDance 后端 + 前端（在项目根目录）
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

source .venv/bin/activate 2>/dev/null || true

echo "Starting EvaDance backend on :8000 ..."
uvicorn EvaDance.backend.main:app --reload --host 0.0.0.0 --port 8000 &
BACK_PID=$!

cleanup() {
  kill $BACK_PID 2>/dev/null
}
trap cleanup EXIT

cd "$ROOT/EvaDance/frontend"
if [ ! -d node_modules ]; then
  npm install
fi
echo "Starting EvaDance frontend on :5173 ..."
npm run dev
