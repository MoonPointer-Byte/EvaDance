#!/bin/bash
# Unified EVA service launcher. Frontends are deliberately managed separately.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODE="${1:-local}"
START_WORKER=""

case "$MODE" in
  local|lan-host|public)
    START_WORKER="1"
    ;;
  client)
    START_WORKER="0"
    ;;
  *)
    echo "Unknown startup mode: $MODE (expected local, lan-host, client, or public)" >&2
    exit 2
    ;;
esac

export EVA_STARTUP_SOURCE="$MODE"
chmod +x "$ROOT/scripts/start-backend.sh" "$ROOT/scripts/start-drama-worker.sh" 2>/dev/null || true
"$ROOT/scripts/start-backend.sh"

if [ "$START_WORKER" = "1" ] && [ "${DRAMA_WORKER_ENABLED:-1}" = "1" ]; then
  "$ROOT/scripts/start-drama-worker.sh"
elif [ "$MODE" = "client" ]; then
  echo "Client mode: Drama Worker is not started; this computer uses Backend/Frontend only."
else
  echo "Drama Worker is disabled by DRAMA_WORKER_ENABLED=${DRAMA_WORKER_ENABLED:-0}."
fi
