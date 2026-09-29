#!/bin/bash
# Local EVA entrypoint: services persist independently from the Vite frontend.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

chmod +x "$ROOT/scripts/start-services.sh" 2>/dev/null || true
"$ROOT/scripts/start-services.sh" local

cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  npm install
fi
echo "Starting EvaDance frontend on :5173 ..."
exec npm run dev
