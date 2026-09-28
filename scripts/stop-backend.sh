#!/bin/bash
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=service-common.sh
source "$ROOT/scripts/service-common.sh"
WATCHDOG_PIDFILE="${EVA_BACKEND_WATCHDOG_PIDFILE:-/tmp/evadance-backend-watchdog.pid}"
BACKEND_PIDFILE="${EVA_BACKEND_PIDFILE:-/tmp/evadance-backend.pid}"
STOP_FLAG="${EVA_BACKEND_STOP_FLAG:-/tmp/evadance-backend-watchdog.stop}"; TERM_GRACE="${EVA_BACKEND_TERM_GRACE:-20}"
wpid="$(cat "$WATCHDOG_PIDFILE" 2>/dev/null || true)"
if service_pid_matches "$wpid" "scripts/backend-watchdog.sh" "$ROOT" "${WATCHDOG_PIDFILE}.meta"; then
  touch "$STOP_FLAG"; service_log backend-control signal "pid=$wpid ppid=$(service_pid_ppid "$wpid") pgid=$(service_pid_pgid "$wpid") signal=TERM shutdown_reason=operator_stop"
  kill -TERM "$wpid" 2>/dev/null || true
  if ! service_wait_exit "$wpid" "$((TERM_GRACE + 5))"; then service_log backend-control force_kill "pid=$wpid signal=KILL shutdown_reason=watchdog_stop_timeout"; kill -KILL "$wpid" 2>/dev/null || true; fi
fi
bpid="$(cat "$BACKEND_PIDFILE" 2>/dev/null || true)"
if service_pid_matches "$bpid" "uvicorn backend.main:app" "$ROOT" "${BACKEND_PIDFILE}.meta"; then
  service_log backend-control signal "pid=$bpid ppid=$(service_pid_ppid "$bpid") pgid=$(service_pid_pgid "$bpid") signal=TERM shutdown_reason=orphan_cleanup"
  kill -TERM "$bpid" 2>/dev/null || true; service_wait_exit "$bpid" "$TERM_GRACE" || kill -KILL "$bpid" 2>/dev/null || true
fi
rm -f "$WATCHDOG_PIDFILE" "${WATCHDOG_PIDFILE}.meta" "$BACKEND_PIDFILE" "${BACKEND_PIDFILE}.meta" "$STOP_FLAG"; rmdir "${WATCHDOG_PIDFILE}.lock" 2>/dev/null || true
echo "EvaDance backend stopped."
