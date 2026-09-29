#!/bin/bash
# Stop only services belonging to this EVA checkout, in dependency order.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODE="${1:-local}"

case "$MODE" in
  local|lan-host|public)
    "$ROOT/scripts/stop-drama-worker.sh" 2>/dev/null || true
    ;;
  client)
    ;;
  *)
    echo "Unknown shutdown mode: $MODE" >&2
    exit 2
    ;;
esac
"$ROOT/scripts/stop-backend.sh" 2>/dev/null || true
