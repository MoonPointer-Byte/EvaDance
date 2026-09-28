#!/bin/bash
# Security boundary: the pre-EVA Drama server must never coexist with EVA.
set -euo pipefail

PORT="${LEGACY_DRAMA_PORT:-8080}"
pids="$(lsof -nP -t -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true)"

for pid in $pids; do
  command_line="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  case "$command_line" in
    *web.backend.app*|*2-1-2-whisper-ocr*)
      echo "Refusing to start EVA: deprecated Drama server is listening on port $PORT (pid=$pid)." >&2
      echo "Stop the legacy server; EVA /api/drama with EVA Session/RBAC is the only supported entrypoint." >&2
      exit 1
      ;;
  esac
done

exit 0
