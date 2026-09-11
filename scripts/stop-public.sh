#!/bin/bash
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
"$ROOT/scripts/stop-backend.sh" 2>/dev/null || true
for f in /tmp/evadance-frontend.pid /tmp/evadance-tunnel.pid; do
  if [ -f "$f" ]; then
    kill "$(cat "$f")" 2>/dev/null || true
    rm -f "$f"
  fi
done
pkill -f "vite --host 0.0.0.0 --port 5173" 2>/dev/null || true
pkill -f "cloudflared tunnel --url" 2>/dev/null || true
rm -f /tmp/evadance-public-url.txt
echo "EvaDance public stack stopped."
