#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=service-common.sh
source "$ROOT/scripts/service-common.sh"
PYTHON="${ROOT}/.venv/bin/python"; [ -x "$PYTHON" ] || PYTHON="$(command -v python3)"
PIDFILE="${DRAMA_WORKER_PID_FILE:-/tmp/evadance-drama-worker.pid}"
CHILD_PIDFILE="${DRAMA_WORKER_CHILD_PID_FILE:-/tmp/evadance-drama-worker-child.pid}"
LOGFILE="${DRAMA_WORKER_LOG:-/tmp/evadance-drama-worker.log}"
export WORKBENCH_WORKER_PID_FILE="$PIDFILE" WORKBENCH_WORKER_CHILD_PID_FILE="$CHILD_PIDFILE"
export PYTHONPATH="${ROOT}/drama_runtime${PYTHONPATH:+:${PYTHONPATH}}"
export EVA_STARTUP_SOURCE="${EVA_STARTUP_SOURCE:-start-drama-worker}"
old_pid="$(cat "$PIDFILE" 2>/dev/null || true)"
if service_pid_matches "$old_pid" "web.backend.worker --supervise" "$ROOT" "${PIDFILE}.meta"; then
  started="$(service_pid_start_time "$old_pid" 2>/dev/null || true)"
  echo "Drama supervisor already running (pid=$old_pid, start_time=${started:-unknown}); reusing the existing Worker."; exit 0
fi
rm -f "$PIDFILE" "${PIDFILE}.meta" "$CHILD_PIDFILE" "${CHILD_PIDFILE}.meta"
mkdir -p "$(dirname "$LOGFILE")"
launcher_pid="$("$PYTHON" - "$PYTHON" "$ROOT" "$LOGFILE" <<'PY'
import os, subprocess, sys
python, root, log_path = sys.argv[1:]
sys.path.insert(0, root)
from backend.bootstrap import bootstrap_environment
bootstrap_environment()
with open(log_path, "a", encoding="utf-8") as log:
    process = subprocess.Popen([python, "-m", "web.backend.worker", "--supervise"], cwd=root,
        env=os.environ.copy(), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        start_new_session=True, close_fds=True)
print(process.pid)
PY
)"
for _ in $(seq 1 60); do
  worker_pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  if service_pid_matches "$worker_pid" "web.backend.worker --supervise" "$ROOT" "${PIDFILE}.meta"; then
    echo "Drama worker running (supervisor pid=$worker_pid, log=$LOGFILE)"; exit 0
  fi
  kill -0 "$launcher_pid" 2>/dev/null || break
  sleep 0.25
done
echo "Drama worker failed to start; last log lines:" >&2; tail -30 "$LOGFILE" >&2 2>/dev/null || true; exit 1
