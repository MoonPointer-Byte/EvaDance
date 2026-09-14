#!/bin/bash
# EvaDance 后端看门狗：进程退出或 /api/health 连续失败时自动重启，保障高可用。
# 用法：
#   ./scripts/backend-watchdog.sh          # 前台（推荐配合 start-backend.sh）
#   EVA_BACKEND_RELOAD=1 ...               # 开发热重载（稳定性较差，HA 默认关闭）
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PORT="${EVA_BACKEND_PORT:-8000}"
HOST="${EVA_BACKEND_HOST:-0.0.0.0}"
HEALTH_URL="${EVA_BACKEND_HEALTH_URL:-http://127.0.0.1:${PORT}/api/health}"
CHECK_INTERVAL="${EVA_BACKEND_CHECK_INTERVAL:-3}"
FAIL_THRESHOLD="${EVA_BACKEND_FAIL_THRESHOLD:-2}"
STARTUP_GRACE="${EVA_BACKEND_STARTUP_GRACE:-45}"
RESTART_BACKOFF="${EVA_BACKEND_RESTART_BACKOFF:-2}"
MAX_BACKOFF="${EVA_BACKEND_MAX_BACKOFF:-30}"
RELOAD="${EVA_BACKEND_RELOAD:-0}"

PIDFILE="${EVA_BACKEND_PIDFILE:-/tmp/evadance-backend.pid}"
WATCHDOG_PIDFILE="${EVA_BACKEND_WATCHDOG_PIDFILE:-/tmp/evadance-backend-watchdog.pid}"
LOGFILE="${EVA_BACKEND_LOG:-/tmp/evadance-backend.log}"
WATCHDOG_LOG="${EVA_BACKEND_WATCHDOG_LOG:-/tmp/evadance-backend-watchdog.log}"
STOP_FLAG="${EVA_BACKEND_STOP_FLAG:-/tmp/evadance-backend-watchdog.stop}"

PYTHON="${ROOT}/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
  PYTHON="$(command -v python3)"
fi

mkdir -p "$(dirname "$LOGFILE")" "$(dirname "$WATCHDOG_LOG")"
echo $$ > "$WATCHDOG_PIDFILE"
rm -f "$STOP_FLAG"

log() {
  # 只打 stderr；由 start-backend 的 nohup 重定向落盘，避免重复写日志
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >&2
}

kill_port_listeners() {
  local pids
  pids="$(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true)"
  if [ -n "$pids" ]; then
    # shellcheck disable=SC2086
    kill $pids 2>/dev/null || true
    sleep 1
    pids="$(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true)"
    if [ -n "$pids" ]; then
      # shellcheck disable=SC2086
      kill -9 $pids 2>/dev/null || true
      sleep 1
    fi
  fi
  pkill -f "uvicorn backend.main:app" 2>/dev/null || true
}

backend_alive() {
  local pid="${1:-}"
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

health_ok() {
  curl -sf -m 3 "$HEALTH_URL" >/dev/null 2>&1
}

start_backend() {
  kill_port_listeners
  rm -f "$PIDFILE"

  # Cursor/Clash 常注入失效本地代理；视觉 API 走直连更稳（EVA_USE_SYSTEM_PROXY=1 可保留）
  if [ "${EVA_USE_SYSTEM_PROXY:-0}" != "1" ]; then
    unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy \
      SOCKS_PROXY SOCKS5_PROXY socks_proxy socks5_proxy \
      GIT_HTTP_PROXY GIT_HTTPS_PROXY || true
  fi

  # 子进程由看门狗显式管理；macOS bash + set -u 下空数组会炸，故分支启动
  if [ "$RELOAD" = "1" ] || [ "$RELOAD" = "true" ] || [ "$RELOAD" = "yes" ]; then
    log "starting uvicorn with --reload (dev)"
    nohup "$PYTHON" -m uvicorn backend.main:app --reload \
      --host "$HOST" --port "$PORT" >>"$LOGFILE" 2>&1 &
  else
    log "starting uvicorn (HA, no reload)"
    nohup "$PYTHON" -m uvicorn backend.main:app \
      --host "$HOST" --port "$PORT" >>"$LOGFILE" 2>&1 &
  fi
  local pid=$!
  echo "$pid" > "$PIDFILE"
  log "uvicorn pid=$pid log=$LOGFILE"

  local i=0
  while [ "$i" -lt "$STARTUP_GRACE" ]; do
    if ! backend_alive "$pid"; then
      log "uvicorn exited during startup"
      return 1
    fi
    if health_ok; then
      log "health ok after ${i}s"
      return 0
    fi
    i=$((i + 1))
    sleep 1
  done
  log "startup grace ${STARTUP_GRACE}s exceeded without healthy response"
  return 1
}

stop_backend() {
  local pid=""
  if [ -f "$PIDFILE" ]; then
    pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  fi
  if backend_alive "$pid"; then
    kill "$pid" 2>/dev/null || true
    sleep 1
    backend_alive "$pid" && kill -9 "$pid" 2>/dev/null || true
  fi
  kill_port_listeners
  rm -f "$PIDFILE"
}

cleanup() {
  log "watchdog stopping (signal)"
  touch "$STOP_FLAG"
  stop_backend
  rm -f "$WATCHDOG_PIDFILE"
  exit 0
}

trap cleanup INT TERM

log "watchdog start root=$ROOT port=$PORT health=$HEALTH_URL interval=${CHECK_INTERVAL}s fail=${FAIL_THRESHOLD}"

backoff="$RESTART_BACKOFF"
fails=0

while [ ! -f "$STOP_FLAG" ]; do
  if [ ! -f "$PIDFILE" ] || ! backend_alive "$(cat "$PIDFILE" 2>/dev/null || true)"; then
    log "backend not running — restart"
    if start_backend; then
      backoff="$RESTART_BACKOFF"
      fails=0
    else
      log "start failed; backoff ${backoff}s"
      stop_backend
      sleep "$backoff"
      backoff=$((backoff * 2))
      if [ "$backoff" -gt "$MAX_BACKOFF" ]; then
        backoff="$MAX_BACKOFF"
      fi
    fi
    continue
  fi

  if health_ok; then
    fails=0
  else
    fails=$((fails + 1))
    log "health fail $fails/$FAIL_THRESHOLD (pid=$(cat "$PIDFILE" 2>/dev/null || echo '?'))"
    if [ "$fails" -ge "$FAIL_THRESHOLD" ]; then
      log "health hung — force restart"
      stop_backend
      fails=0
      sleep "$backoff"
      backoff=$((backoff * 2))
      if [ "$backoff" -gt "$MAX_BACKOFF" ]; then
        backoff="$MAX_BACKOFF"
      fi
      continue
    fi
  fi

  sleep "$CHECK_INTERVAL"
done

log "stop flag seen; exiting"
stop_backend
rm -f "$WATCHDOG_PIDFILE" "$STOP_FLAG"
