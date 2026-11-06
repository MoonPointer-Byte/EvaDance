#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
test "$(uname -s)" = Darwin && test "$(uname -m)" = arm64
test -x "$ROOT/.venv/bin/python" && test -f "$ROOT/.env" || {
  echo "尚未安装：请先双击「同事」安装 EVA.command"; exit 2;
}
export PATH="$ROOT/runtime/node/bin:$ROOT/vendor/ffmpeg/arm64:$ROOT/.venv/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
RUN="$ROOT/.runtime"; mkdir -p "$RUN"; chmod 700 "$RUN"
export EVA_BACKEND_PIDFILE="$RUN/backend.pid"
export EVA_BACKEND_WATCHDOG_PIDFILE="$RUN/backend-watchdog.pid"
export EVA_BACKEND_STOP_FLAG="$RUN/backend-watchdog.stop"
export EVA_BACKEND_LOG="$RUN/backend.log"
export EVA_BACKEND_WATCHDOG_LOG="$RUN/backend-watchdog.log"
port_pid() { lsof -nP -tiTCP:"$1" -sTCP:LISTEN 2>/dev/null | head -1 || true; }
ensure_own_port() {
  local pid expected observed
  pid="$(port_pid "$1")"; [ -z "$pid" ] && return 0
  expected="$ROOT"; [ "$1" = 5173 ] && expected="$ROOT/frontend"
  observed="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -1)"
  if [ "$observed" != "$expected" ]; then
    echo "端口 $1 已被另一程序占用（PID $pid），未停止其他应用。"
    exit 3
  fi
}
ensure_own_port 8000
ensure_own_port 5173
echo "启动本地 EVA 后端（客户端模式，不启动中央 XMP/Drama Worker）……"
"$ROOT/scripts/start-services.sh" client
if [ -z "$(port_pid 5173)" ]; then
  echo "启动本地前端……"
  (cd "$ROOT/frontend" && nohup "$ROOT/runtime/node/bin/node" \
    "$ROOT/frontend/node_modules/vite/bin/vite.js" --host 127.0.0.1 --port 5173 --strictPort \
    >>"$RUN/frontend.log" 2>&1 < /dev/null & echo "$!" >"$RUN/frontend.pid")
fi
ok=0
for i in $(seq 1 50); do
  if curl --noproxy '*' -sf --max-time 2 http://127.0.0.1:5173/ >/dev/null; then ok=1; break; fi
  sleep 1
done
if [ "$ok" != 1 ]; then
  echo "前端未就绪，请查看 $RUN/frontend.log"; exit 4
fi
echo "EVA 本地页面：http://127.0.0.1:5173/"
echo "数据库连接地址来自项目根目录 client.env；账号与管理员共享。"
open http://127.0.0.1:5173/ >/dev/null 2>&1 || true
echo "本地客户端已启动。"
