#!/bin/bash
set -u

PIDFILE="${DRAMA_WORKER_PID_FILE:-/tmp/evadance-drama-worker.pid}"
if [ -f "$PIDFILE" ]; then
  worker_pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  if [ -n "$worker_pid" ]; then
    kill "$worker_pid" 2>/dev/null || true
    for _ in $(seq 1 20); do
      kill -0 "$worker_pid" 2>/dev/null || break
      sleep 0.25
    done
    kill -0 "$worker_pid" 2>/dev/null && kill -9 "$worker_pid" 2>/dev/null || true
  fi
  rm -f "$PIDFILE"
fi
pkill -f "web.backend.worker --supervise" 2>/dev/null || true
echo "Drama worker stopped."
