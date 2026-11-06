#!/bin/bash
# Stop only the current client's own EVA backend/frontend processes.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/lib-common.sh"
ROOT="$(lan_project_root)"
cd "$ROOT"
RUN="$ROOT/.runtime"
lan_say "EvaDance - 安全停止客户端"
# Backend stop uses the project's PID/command/cwd identity checks.
"$ROOT/scripts/stop-services.sh" client 2>/dev/null || true
# Frontend: only signal the exact PID recorded by this installation, after
# checking both its command and working directory. Never pkill or kill a port.
PIDFILE="$RUN/frontend.pid"
if [ -f "$PIDFILE" ]; then
  PID="$(cat "$PIDFILE" 2>/dev/null || true)"
  if [[ "$PID" =~ ^[0-9]+$ ]] && kill -0 "$PID" 2>/dev/null; then
    CMD="$(ps -p "$PID" -o command= 2>/dev/null || true)"
    CWD="$(lsof -a -p "$PID" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -1 || true)"
    if [[ "$CMD" == *"vite"* && "$CWD" == "$ROOT/frontend" ]]; then
      kill -TERM "$PID" 2>/dev/null || true
      for _ in $(seq 1 15); do
        kill -0 "$PID" 2>/dev/null || break
        sleep 1
      done
      if kill -0 "$PID" 2>/dev/null; then
        echo "前端 PID $PID 未在 15 秒内退出；未强杀，请检查 $RUN/frontend.log"
      else
        rm -f "$PIDFILE"
      fi
    else
      echo "PID 文件对应的进程身份不匹配；未触碰 PID $PID。"
    fi
  else
    rm -f "$PIDFILE"
  fi
fi
lan_ok "客户端停止检查完成"
