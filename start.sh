#!/bin/bash
# 在 EvaDance 项目根目录同时启动后端 + 前端
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

if [ -f .venv/bin/activate ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

PYTHON="${ROOT}/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
  PYTHON="$(command -v python3)"
fi

echo "Starting EvaDance backend on :8000 ..."
"$PYTHON" -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000 &
BACK_PID=$!

cleanup() {
  kill $BACK_PID 2>/dev/null
}
trap cleanup EXIT

cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  npm install
fi
echo "Starting EvaDance frontend on :5173 ..."
npm run dev
