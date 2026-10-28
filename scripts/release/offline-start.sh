#!/bin/bash
set -euo pipefail
BUNDLE="$1";APP="$BUNDLE/app";RUNTIME="$BUNDLE/runtime"
[ -x "$APP/.venv/bin/python" ] && [ -f "$APP/.env" ] || { echo "请先双击「安装 EVA.command」";exit 1; }
export PATH="$RUNTIME/node-v22.23.4-darwin-arm64/bin:$APP/vendor/ffmpeg/arm64:$APP/.venv/bin:$PATH"
export EVA_BACKEND_WATCHDOG_PIDFILE="$RUNTIME/evadance-backend.pid"
export EVA_BACKEND_WATCHDOG_LOG="$RUNTIME/evadance-backend.log"
export EVA_STARTUP_SOURCE=client DRAMA_WORKER_ENABLED=0
# Never stop or reassign another live EVA instance on this computer.
for port in 8000 5173;do
 if lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | grep -q .;then
  echo "端口 $port 已被其他程序占用，拒绝启动以免影响旧 EVA。请先确认关闭旧实例。";exit 1
 fi
done
cd "$APP"
set -a
# Created by offline installer with shell-escaped values (client supplied).
source "$APP/.env"
set +a
echo "正在启动 EVA 本机后端……"
"$APP/scripts/start-services.sh" client
echo "正在启动 EVA 前端……"
cd "$APP/frontend"
nohup npm run dev -- --host 127.0.0.1 --port 5173 > "$RUNTIME/frontend.log" 2>&1 &
echo $! > "$RUNTIME/frontend.pid"
for i in $(seq 1 30);do
 if curl -sf --max-time 2 http://127.0.0.1:5173/ > /dev/null;then
  echo "EVA 已启动 http://127.0.0.1:5173"
  open http://127.0.0.1:5173
  exit 0
 fi
 sleep 1
done
echo "前端未启动成功，请查看 $RUNTIME/frontend.log";exit 1
