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

echo "Starting EvaDance backend on :8000 (watchdog HA) ..."
chmod +x "$ROOT/scripts/start-backend.sh" "$ROOT/scripts/stop-backend.sh" 2>/dev/null || true
"$ROOT/scripts/start-backend.sh"

if [ "${DRAMA_WORKER_ENABLED:-1}" = "1" ]; then
  chmod +x "$ROOT/scripts/start-drama-worker.sh" "$ROOT/scripts/stop-drama-worker.sh" 2>/dev/null || true
  "$ROOT/scripts/start-drama-worker.sh"
fi

cleanup() {
  "$ROOT/scripts/stop-drama-worker.sh" 2>/dev/null || true
  "$ROOT/scripts/stop-backend.sh" 2>/dev/null || true
}
trap cleanup EXIT

cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  npm install
fi
echo "Starting EvaDance frontend on :5173 ..."
npm run dev
