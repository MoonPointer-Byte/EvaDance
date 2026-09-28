#!/bin/bash
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=service-common.sh
source "$ROOT/scripts/service-common.sh"
PIDFILE="${DRAMA_WORKER_PID_FILE:-/tmp/evadance-drama-worker.pid}"
CHILD_PIDFILE="${DRAMA_WORKER_CHILD_PID_FILE:-/tmp/evadance-drama-worker-child.pid}"
DRAMA_WORKER_STOP_GRACE="${DRAMA_WORKER_STOP_GRACE:-60}"
CHILD_TERM_GRACE="${DRAMA_WORKER_CHILD_TERM_GRACE:-15}"
supervisor_pid="$(cat "$PIDFILE" 2>/dev/null || true)"
child_pid="$(cat "$CHILD_PIDFILE" 2>/dev/null || true)"

if service_pid_matches "$supervisor_pid" "web.backend.worker --supervise" "$ROOT" "${PIDFILE}.meta"; then
  service_log drama-control signal "service_target=supervisor pid=$supervisor_pid ppid=$(service_pid_ppid "$supervisor_pid") pgid=$(service_pid_pgid "$supervisor_pid") signal=TERM shutdown_reason=operator_stop"
  kill -TERM "$supervisor_pid" 2>/dev/null || true
  service_wait_exit "$supervisor_pid" "$DRAMA_WORKER_STOP_GRACE" || true
fi

child_pid="$(cat "$CHILD_PIDFILE" 2>/dev/null || printf '%s' "$child_pid")"
if service_pid_matches "$child_pid" "web.backend.worker --db" "$ROOT" "${CHILD_PIDFILE}.meta"; then
  service_log drama-control signal "service_target=worker-child pid=$child_pid ppid=$(service_pid_ppid "$child_pid") pgid=$(service_pid_pgid "$child_pid") signal=TERM shutdown_reason=grace_timeout"
  kill -TERM "$child_pid" 2>/dev/null || true
  if ! service_wait_exit "$child_pid" "$CHILD_TERM_GRACE"; then
    service_log drama-control force_kill "service_target=worker-child pid=$child_pid signal=KILL shutdown_reason=term_timeout"
    kill -9 "$child_pid" 2>/dev/null || true
  fi
fi
if service_pid_matches "$supervisor_pid" "web.backend.worker --supervise" "$ROOT" "${PIDFILE}.meta"; then
  service_log drama-control force_kill "service_target=supervisor pid=$supervisor_pid signal=KILL shutdown_reason=child_shutdown_timeout"
  kill -9 "$supervisor_pid" 2>/dev/null || true
fi
rm -f "$PIDFILE" "${PIDFILE}.meta" "$CHILD_PIDFILE" "${CHILD_PIDFILE}.meta"
echo "Drama worker stopped."
