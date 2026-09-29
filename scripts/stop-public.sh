#!/bin/bash
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
"$ROOT/scripts/stop-services.sh" public 2>/dev/null || true
for f in /tmp/evadance-frontend.pid /tmp/evadance-tunnel.pid; do
  if [ -f "$f" ]; then
    old_pid="$(cat "$f" 2>/dev/null || true)"
    if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null; then
      old_cmd="$(ps -p "$old_pid" -o command= 2>/dev/null || true)"
      case "$old_cmd" in
        *vite*5173*|*cloudflared*tunnel*) kill "$old_pid" 2>/dev/null || true ;;
      esac
    fi
    rm -f "$f"
  fi
done
rm -f /tmp/evadance-public-url.txt
echo "EvaDance public stack stopped."
