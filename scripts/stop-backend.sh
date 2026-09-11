#!/bin/bash
# 停止后端看门狗与 uvicorn
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STOP_FLAG="${EVA_BACKEND_STOP_FLAG:-/tmp/evadance-backend-watchdog.stop}"
WATCHDOG_PIDFILE="${EVA_BACKEND_WATCHDOG_PIDFILE:-/tmp/evadance-backend-watchdog.pid}"
PIDFILE="${EVA_BACKEND_PIDFILE:-/tmp/evadance-backend.pid}"
PORT="${EVA_BACKEND_PORT:-8000}"

touch "$STOP_FLAG"

if [ -f "$WATCHDOG_PIDFILE" ]; then
  wpid="$(cat "$WATCHDOG_PIDFILE" 2>/dev/null || true)"
  if [ -n "$wpid" ]; then
    kill "$wpid" 2>/dev/null || true
    sleep 1
    kill -0 "$wpid" 2>/dev/null && kill -9 "$wpid" 2>/dev/null || true
  fi
  rm -f "$WATCHDOG_PIDFILE"
fi

# 兜底：按脚本路径杀掉残留看门狗
pkill -f "scripts/backend-watchdog.sh" 2>/dev/null || true

if [ -f "$PIDFILE" ]; then
  bpid="$(cat "$PIDFILE" 2>/dev/null || true)"
  if [ -n "$bpid" ]; then
    kill "$bpid" 2>/dev/null || true
    sleep 1
    kill -0 "$bpid" 2>/dev/null && kill -9 "$bpid" 2>/dev/null || true
  fi
  rm -f "$PIDFILE"
fi

lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | xargs kill -9 2>/dev/null || true
pkill -f "uvicorn backend.main:app" 2>/dev/null || true
rm -f "$STOP_FLAG"
echo "EvaDance backend stopped."
