#!/bin/bash
# 仅启动 FastAPI 后端（看门狗守护：崩了/卡死会自动拉起）
# 前台：直接跑 watchdog；后台：USE_DAEMON=1 ./backend/start.sh
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
chmod +x "$ROOT/scripts/backend-watchdog.sh" "$ROOT/scripts/start-backend.sh" 2>/dev/null || true

if [ "${USE_DAEMON:-0}" = "1" ]; then
  exec "$ROOT/scripts/start-backend.sh"
fi

exec "$ROOT/scripts/backend-watchdog.sh"
