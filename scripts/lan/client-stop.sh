#!/bin/bash
# 同事电脑：停止本机 EvaDance
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib-common.sh
source "$HERE/lib-common.sh"
ROOT="$(lan_project_root)"
cd "$ROOT"

lan_say "EvaDance - 停止 (客户端)"

chmod +x "$ROOT/scripts/stop-services.sh" 2>/dev/null || true
"$ROOT/scripts/stop-services.sh" client 2>/dev/null || true

if [ -f /tmp/evadance-lan-frontend.pid ]; then
  kill "$(cat /tmp/evadance-lan-frontend.pid)" 2>/dev/null || true
  rm -f /tmp/evadance-lan-frontend.pid
fi
pkill -f "vite --host 127.0.0.1 --port 5173" 2>/dev/null || true
pkill -f "vite.*5173" 2>/dev/null || true
lsof -tiTCP:5173 -sTCP:LISTEN 2>/dev/null | xargs kill -9 2>/dev/null || true

lan_ok "已停止本机前后端"
lan_msg "EvaDance" "已停止本机 EvaDance。"
