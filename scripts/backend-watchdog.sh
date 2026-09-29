#!/bin/bash
# Restart only a dead or repeatedly non-live EVA Backend. Readiness never causes a kill.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
# shellcheck source=service-common.sh
source "$ROOT/scripts/service-common.sh"
"$ROOT/scripts/assert-no-legacy-drama.sh"

PORT="${EVA_BACKEND_PORT:-8000}"; HOST="${EVA_BACKEND_HOST:-0.0.0.0}"
LIVE_URL="${EVA_BACKEND_LIVE_URL:-http://127.0.0.1:${PORT}/api/health/live}"
CHECK_INTERVAL="${EVA_BACKEND_CHECK_INTERVAL:-3}"; FAIL_THRESHOLD="${EVA_BACKEND_FAIL_THRESHOLD:-5}"
STARTUP_GRACE="${EVA_BACKEND_STARTUP_GRACE:-30}"; TERM_GRACE="${EVA_BACKEND_TERM_GRACE:-20}"
RESTART_BACKOFF="${EVA_BACKEND_RESTART_BACKOFF:-2}"; MAX_BACKOFF="${EVA_BACKEND_MAX_BACKOFF:-30}"
RELOAD="${EVA_BACKEND_RELOAD:-0}"; STARTUP_SOURCE="${EVA_STARTUP_SOURCE:-direct-watchdog}"
PIDFILE="${EVA_BACKEND_PIDFILE:-/tmp/evadance-backend.pid}"
WATCHDOG_PIDFILE="${EVA_BACKEND_WATCHDOG_PIDFILE:-/tmp/evadance-backend-watchdog.pid}"
LOGFILE="${EVA_BACKEND_LOG:-/tmp/evadance-backend.log}"
STOP_FLAG="${EVA_BACKEND_STOP_FLAG:-/tmp/evadance-backend-watchdog.stop}"
WATCHDOG_META="${WATCHDOG_PIDFILE}.meta"; BACKEND_META="${PIDFILE}.meta"; LOCKDIR="${WATCHDOG_PIDFILE}.lock"
PYTHON="${ROOT}/.venv/bin/python"; [ -x "$PYTHON" ] || PYTHON="$(command -v python3)"
mkdir -p "$(dirname "$LOGFILE")"

if ! mkdir "$LOCKDIR" 2>/dev/null; then
  existing="$(cat "$WATCHDOG_PIDFILE" 2>/dev/null || true)"
  if service_pid_matches "$existing" "scripts/backend-watchdog.sh" "$ROOT" "$WATCHDOG_META"; then
    service_log backend-watchdog already_running "pid=$existing root=$ROOT startup_source=$STARTUP_SOURCE"; exit 0
  fi
  rm -rf "$LOCKDIR" 2>/dev/null || true
  mkdir "$LOCKDIR" 2>/dev/null || { service_log backend-watchdog singleton_lock_failed "root=$ROOT"; exit 1; }
fi
echo $$ > "$WATCHDOG_PIDFILE"
service_write_identity "$WATCHDOG_META" $$ backend-watchdog "$ROOT" "$STARTUP_SOURCE"
rm -f "$STOP_FLAG"

backend_alive() { service_pid_matches "${1:-}" "uvicorn backend.main:app" "$ROOT" "$BACKEND_META"; }
last_health_error=""
liveness_ok() {
  local output
  output="$(curl -fsS --max-time 2 "$LIVE_URL" 2>&1)" || { last_health_error="${output//$'\n'/ }"; return 1; }
  last_health_error=""; return 0
}
log_process() {
  local event="$1" pid="$2"; shift 2
  service_log backend-watchdog "$event" "pid=$pid ppid=$(service_pid_ppid "$pid") pgid=$(service_pid_pgid "$pid") startup_source=$STARTUP_SOURCE $*"
}
stop_backend_pid() {
  local reason="$1" pid
  pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  if ! backend_alive "$pid"; then rm -f "$PIDFILE" "$BACKEND_META"; return 0; fi
  log_process signal "$pid" "signal=TERM shutdown_reason=$reason"
  kill -TERM "$pid" 2>/dev/null || true
  if service_wait_exit "$pid" "$TERM_GRACE"; then
    log_process exited "$pid" "signal=TERM shutdown_reason=$reason exit_code=0"
  else
    log_process force_kill "$pid" "signal=KILL shutdown_reason=$reason term_grace=${TERM_GRACE}s"
    kill -KILL "$pid" 2>/dev/null || true; service_wait_exit "$pid" 3 || true
  fi
  rm -f "$PIDFILE" "$BACKEND_META"
}
start_backend() {
  local existing pid i
  existing="$(cat "$PIDFILE" 2>/dev/null || true)"
  if backend_alive "$existing"; then log_process already_running "$existing" "reason=validated_pid"; return 0; fi
  rm -f "$PIDFILE" "$BACKEND_META"
  if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    service_log backend-watchdog port_in_use "port=$PORT action=refuse_to_kill_foreign_listener"; return 1
  fi
  if [ "${EVA_USE_SYSTEM_PROXY:-0}" != "1" ]; then
    unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy SOCKS_PROXY SOCKS5_PROXY socks_proxy socks5_proxy GIT_HTTP_PROXY GIT_HTTPS_PROXY || true
  fi
  service_log backend-watchdog spawn "startup_source=$STARTUP_SOURCE port=$PORT reload=$RELOAD"
  if [ "$RELOAD" = "1" ] || [ "$RELOAD" = "true" ] || [ "$RELOAD" = "yes" ]; then
    nohup "$PYTHON" -m uvicorn backend.main:app --reload --host "$HOST" --port "$PORT" >>"$LOGFILE" 2>&1 &
  else
    nohup "$PYTHON" -m uvicorn backend.main:app --host "$HOST" --port "$PORT" >>"$LOGFILE" 2>&1 &
  fi
  pid=$!; echo "$pid" > "$PIDFILE"; service_write_identity "$BACKEND_META" "$pid" backend "$ROOT" "$STARTUP_SOURCE"
  log_process spawned "$pid" "log=$LOGFILE"
  i=0
  while [ "$i" -lt "$STARTUP_GRACE" ]; do
    backend_alive "$pid" || { log_process exited_during_startup "$pid" "exit_code=unknown"; return 1; }
    if liveness_ok; then log_process live "$pid" "startup_seconds=$i"; return 0; fi
    i=$((i + 1)); sleep 1
  done
  log_process startup_liveness_timeout "$pid" "failures=$STARTUP_GRACE last_health_error=${last_health_error:-none}"
  stop_backend_pid startup_liveness_timeout; return 1
}
cleanup() {
  local signal="${1:-EXIT}"
  service_log backend-watchdog shutdown "pid=$$ ppid=$PPID pgid=$(service_pid_pgid $$) signal=$signal shutdown_reason=watchdog_stop"
  touch "$STOP_FLAG"; stop_backend_pid "watchdog_${signal}"
  rm -f "$WATCHDOG_PIDFILE" "$WATCHDOG_META" "$STOP_FLAG"; rmdir "$LOCKDIR" 2>/dev/null || true; exit 0
}
trap 'cleanup TERM' TERM; trap 'cleanup INT' INT
service_log backend-watchdog started "pid=$$ ppid=$PPID pgid=$(service_pid_pgid $$) root=$ROOT live_url=$LIVE_URL fail_threshold=$FAIL_THRESHOLD startup_source=$STARTUP_SOURCE"
backoff="$RESTART_BACKOFF"; fails=0
while [ ! -f "$STOP_FLAG" ]; do
  pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  if ! backend_alive "$pid"; then
    service_log backend-watchdog restart "reason=backend_dead previous_pid=${pid:-none}"
    if start_backend; then backoff="$RESTART_BACKOFF"; fails=0; else sleep "$backoff"; backoff=$((backoff * 2)); [ "$backoff" -gt "$MAX_BACKOFF" ] && backoff="$MAX_BACKOFF"; fi
    continue
  fi
  if liveness_ok; then fails=0; else
    fails=$((fails + 1)); log_process liveness_failed "$pid" "failures=$fails threshold=$FAIL_THRESHOLD last_health_error=${last_health_error:-none}"
    if [ "$fails" -ge "$FAIL_THRESHOLD" ]; then
      log_process restart "$pid" "reason=liveness_failed failures=$fails last_health_error=${last_health_error:-none}"
      stop_backend_pid liveness_failed; fails=0; sleep "$backoff"; backoff=$((backoff * 2)); [ "$backoff" -gt "$MAX_BACKOFF" ] && backoff="$MAX_BACKOFF"; continue
    fi
  fi
  sleep "$CHECK_INTERVAL"
done
cleanup STOP_FLAG
