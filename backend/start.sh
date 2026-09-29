#!/bin/bash
# Backend-only compatibility entrypoint. It delegates all lifecycle behavior
# to the same validated launcher used by the other EVA modes.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
chmod +x "$ROOT/scripts/start-backend.sh" "$ROOT/scripts/assert-no-legacy-drama.sh" 2>/dev/null || true
"$ROOT/scripts/assert-no-legacy-drama.sh"
exec "$ROOT/scripts/start-backend.sh"
