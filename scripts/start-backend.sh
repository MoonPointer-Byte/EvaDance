#!/bin/bash
# 以后台守护方式启动后端看门狗（崩溃/卡死自动重启）
# 使用独立 session，避免被 Cursor/终端进程组一并杀掉
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WATCHDOG="$ROOT/scripts/backend-watchdog.sh"
STOP_FLAG="${EVA_BACKEND_STOP_FLAG:-/tmp/evadance-backend-watchdog.stop}"
WATCHDOG_PIDFILE="${EVA_BACKEND_WATCHDOG_PIDFILE:-/tmp/evadance-backend-watchdog.pid}"
WATCHDOG_LOG="${EVA_BACKEND_WATCHDOG_LOG:-/tmp/evadance-backend-watchdog.log}"
PORT="${EVA_BACKEND_PORT:-8000}"
HEALTH_URL="${EVA_BACKEND_HEALTH_URL:-http://127.0.0.1:${PORT}/api/health}"
PYTHON="${ROOT}/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
  PYTHON="$(command -v python3)"
fi

chmod +x "$WATCHDOG" "$ROOT/scripts/stop-backend.sh" 2>/dev/null || true

if [ -f "$WATCHDOG_PIDFILE" ]; then
  old="$(cat "$WATCHDOG_PIDFILE" 2>/dev/null || true)"
  if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then
    if curl -sf -m 3 "$HEALTH_URL" >/dev/null 2>&1; then
      echo "backend watchdog already running (pid=$old), health ok"
      exit 0
    fi
    echo "watchdog pid=$old alive but unhealthy — restarting"
    "$ROOT/scripts/stop-backend.sh" || true
  fi
fi

rm -f "$STOP_FLAG"
if [ -f /tmp/evadance-backend.pid ]; then
  kill "$(cat /tmp/evadance-backend.pid)" 2>/dev/null || true
fi
lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | xargs kill -9 2>/dev/null || true
pkill -f "uvicorn backend.main:app" 2>/dev/null || true
pkill -f "scripts/backend-watchdog.sh" 2>/dev/null || true
sleep 1

# start_new_session=True：脱离终端/Cursor 进程组，崩溃后仍由看门狗拉起
"$PYTHON" - "$WATCHDOG" "$WATCHDOG_LOG" "$ROOT" <<'PY'
import os, subprocess, sys
watchdog, log_path, root = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
logf = open(log_path, "a", encoding="utf-8")
subprocess.Popen(
    [watchdog],
    stdin=subprocess.DEVNULL,
    stdout=logf,
    stderr=subprocess.STDOUT,
    cwd=root,
    start_new_session=True,
    close_fds=True,
)
print("backend watchdog starting (log=%s)" % log_path)
PY

ok=0
for i in $(seq 1 60); do
  if curl -sf -m 3 "$HEALTH_URL" >/dev/null 2>&1; then
    ok=1
    break
  fi
  sleep 1
done

if [ "$ok" -eq 1 ]; then
  echo "backend healthy: $HEALTH_URL"
  [ -f "$WATCHDOG_PIDFILE" ] && echo "watchdog pid=$(cat "$WATCHDOG_PIDFILE")"
  exit 0
fi

echo "backend failed to become healthy — last watchdog log:"
tail -30 "$WATCHDOG_LOG" 2>/dev/null || true
exit 1
