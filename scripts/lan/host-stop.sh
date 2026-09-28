#!/bin/bash
# 管理员本机：停止前后端（不停 MySQL）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib-common.sh
source "$HERE/lib-common.sh"
ROOT="$(lan_project_root)"
cd "$ROOT"
lan_bootstrap_path

lan_say "EvaDance - 停止 (管理员本机)"

chmod +x "$ROOT/scripts/stop-services.sh" 2>/dev/null || true
"$ROOT/scripts/stop-services.sh" lan-host 2>/dev/null || true

if [ -f /tmp/evadance-lan-frontend.pid ]; then
  kill "$(cat /tmp/evadance-lan-frontend.pid)" 2>/dev/null || true
  rm -f /tmp/evadance-lan-frontend.pid
fi
if [ -f /tmp/evadance-frontend.pid ]; then
  kill "$(cat /tmp/evadance-frontend.pid)" 2>/dev/null || true
  rm -f /tmp/evadance-frontend.pid
fi
pkill -f "vite --host 127.0.0.1 --port 5173" 2>/dev/null || true
pkill -f "vite --host 0.0.0.0 --port 5173" 2>/dev/null || true
pkill -f "vite.*5173" 2>/dev/null || true
lsof -tiTCP:5173 -sTCP:LISTEN 2>/dev/null | xargs kill -9 2>/dev/null || true

lan_ok "前后端已停止（MySQL 仍保持运行，供同事连接）"
lan_msg "EvaDance" "管理员本机前后端已停止。

MySQL 如需继续给同事用，请不要关电脑、不要停数据库。"
