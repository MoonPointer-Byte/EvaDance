#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${ROOT}/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
  PYTHON="$(command -v python3)"
fi

PIDFILE="${DRAMA_WORKER_PID_FILE:-/tmp/evadance-drama-worker.pid}"
LOGFILE="${DRAMA_WORKER_LOG:-/tmp/evadance-drama-worker.log}"
export DRAMA_DATA_ROOT="${DRAMA_DATA_ROOT:-${ROOT}/data/drama}"
export DRAMA_CONFIG_ROOT="${DRAMA_CONFIG_ROOT:-${DRAMA_DATA_ROOT}/config}"
export WORKBENCH_WORKER_PID_FILE="$PIDFILE"
export DRAMA_DISABLE_LEGACY_BOOTSTRAP=1
export PYTHONPATH="${ROOT}/drama_runtime${PYTHONPATH:+:${PYTHONPATH}}"

if [ -f "$PIDFILE" ]; then
  old_pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null; then
    echo "Drama worker already running (pid=$old_pid)"
    exit 0
  fi
fi

mkdir -p "$DRAMA_DATA_ROOT" "$(dirname "$LOGFILE")"
if [ ! -d "$DRAMA_CONFIG_ROOT" ]; then
  mkdir -p "$(dirname "$DRAMA_CONFIG_ROOT")"
  cp -R "${ROOT}/drama_runtime/config" "$DRAMA_CONFIG_ROOT"
fi

nohup "$PYTHON" -m web.backend.worker --supervise >>"$LOGFILE" 2>&1 &
echo "Drama worker starting (pid=$!, log=$LOGFILE)"
