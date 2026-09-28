#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=service-common.sh
source "$ROOT/scripts/service-common.sh"
WATCHDOG="$ROOT/scripts/backend-watchdog.sh"; PIDFILE="${EVA_BACKEND_WATCHDOG_PIDFILE:-/tmp/evadance-backend-watchdog.pid}"
META="${PIDFILE}.meta"; LOG="${EVA_BACKEND_WATCHDOG_LOG:-/tmp/evadance-backend-watchdog.log}"
PORT="${EVA_BACKEND_PORT:-8000}"; LIVE_URL="${EVA_BACKEND_LIVE_URL:-http://127.0.0.1:${PORT}/api/health/live}"
PYTHON="${ROOT}/.venv/bin/python"; [ -x "$PYTHON" ] || PYTHON="$(command -v python3)"
chmod +x "$WATCHDOG" "$ROOT/scripts/stop-backend.sh" "$ROOT/scripts/assert-no-legacy-drama.sh" "$ROOT/scripts/service-common.sh" 2>/dev/null || true
"$ROOT/scripts/assert-no-legacy-drama.sh"
old="$(cat "$PIDFILE" 2>/dev/null || true)"
if service_pid_matches "$old" "scripts/backend-watchdog.sh" "$ROOT" "$META"; then
  started="$(service_pid_start_time "$old" 2>/dev/null || true)"
  echo "Backend watchdog already running (pid=$old, start_time=${started:-unknown}); reusing the existing service."; exit 0
fi
rm -f "$PIDFILE" "$META"; rmdir "${PIDFILE}.lock" 2>/dev/null || true; mkdir -p "$(dirname "$LOG")"
EVA_STARTUP_SOURCE="${EVA_STARTUP_SOURCE:-start-backend}" "$PYTHON" - "$WATCHDOG" "$LOG" "$ROOT" <<'PY'
import os, subprocess, sys
watchdog, log_path, root = sys.argv[1:]
with open(log_path, "a", encoding="utf-8") as log:
    process = subprocess.Popen([watchdog], cwd=root, env=os.environ.copy(), stdin=subprocess.DEVNULL,
        stdout=log, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
print(process.pid)
PY
for _ in $(seq 1 40); do
  wpid="$(cat "$PIDFILE" 2>/dev/null || true)"
  if service_pid_matches "$wpid" "scripts/backend-watchdog.sh" "$ROOT" "$META" && curl -fsS --max-time 2 "$LIVE_URL" >/dev/null 2>&1; then
    echo "Backend live: $LIVE_URL (watchdog pid=$wpid)"; exit 0
  fi
  sleep 0.5
done
echo "Backend watchdog started but liveness is not ready; see $LOG" >&2; exit 1
