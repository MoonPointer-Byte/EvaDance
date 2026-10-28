#!/bin/bash
set -euo pipefail
BUNDLE="$1";APP="$BUNDLE/app";RUNTIME="$BUNDLE/runtime"
export EVA_BACKEND_WATCHDOG_PIDFILE="$RUNTIME/evadance-backend.pid"
export EVA_BACKEND_WATCHDOG_LOG="$RUNTIME/evadance-backend.log"
if [ -f "$RUNTIME/frontend.pid" ];then
 pid="$(cat "$RUNTIME/frontend.pid" 2>/dev/null || true)"
 if [ -n "$pid" ] && ps -p "$pid" -o command= 2>/dev/null | grep -q "$APP/frontend";then
  kill "$pid" || true
 fi
 rm -f "$RUNTIME/frontend.pid"
fi
if [ -x "$APP/scripts/stop-services.sh" ];then "$APP/scripts/stop-services.sh" client;fi
echo "已请求关闭此安装目录的 EVA 服务；不会关闭其他 EVA 实例"
