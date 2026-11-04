#!/bin/bash
# Run as apple through a SYSTEM LaunchDaemon after boot, without interactive login.
set -euo pipefail
export HOME=/Users/apple PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
CONFIG='/Library/Application Support/EvaDance/production.conf'
[ -f "$CONFIG" ] || { echo "Missing $CONFIG"; exit 2; }
source "$CONFIG"
: "${EVA_PROJECT_ROOT:?missing EVA_PROJECT_ROOT}"
: "${EVA_EXPECTED_SHA:?missing EVA_EXPECTED_SHA}"
ROOT="$EVA_PROJECT_ROOT"
LOGROOT="$HOME/Library/Logs/EvaDance"
RUNROOT="$HOME/Library/Application Support/EvaDance/run"
mkdir -p "$LOGROOT" "$RUNROOT"
chmod 700 "$RUNROOT"
log(){ printf '[%s] %s\n' "$(date '+%F %T')" "$*"; }
port_pid(){ lsof -nP -tiTCP:"$1" -sTCP:LISTEN | head -1 || true; }
proc_cwd(){ lsof -a -p "$1" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p'|head -1; }
while :;do
  if ! mount|grep -Fq 'on /Volumes/1T移动硬盘 (';then
    log 'Waiting for original external volume to mount';sleep 30;continue
  fi
  if [ ! -L "$ROOT/data" ] || [ ! -d "$ROOT/data/tools/video-review" ] || [ ! -f "$ROOT/.env" ];then
    log 'Waiting for production data link and configuration';sleep 30;continue
  fi
  if [ "$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || true)" != "$EVA_EXPECTED_SHA" ];then
    log 'Version pin mismatch: refusing wrong release';sleep 30;continue
  fi
  if ! grep -Eq '^MYSQL_HOST=(127\.0\.0\.1|localhost)$' "$ROOT/.env" ||
     ! grep -Eq '^XMP_SERVICE_MODE=legacy$' "$ROOT/.env" ||
     ! grep -Eq '^EVA_XMP_LEGACY_SINGLE_OWNER=1$' "$ROOT/.env" ||
     ! grep -Eq '^EVA_XMP_CENTRAL_SYNC_OWNER=1$' "$ROOT/.env";then
    log 'Central DB/XMP singleton preflight failed';sleep 30;continue
  fi
  if ! lsof -nP -iTCP:3306 -sTCP:LISTEN >/dev/null 2>&1;then
    log 'Waiting for local MySQL';sleep 15;continue
  fi
  conflict=0
  for port in 8000 5173;do
    pid="$(port_pid "$port")"
    if [ -n "$pid" ];then
      desired="$ROOT";[ "$port" = 5173 ] && desired="$ROOT/frontend"
      if [ "$(proc_cwd "$pid")" != "$desired" ];then
        log "Port $port belongs to an unrecognized process";conflict=1
      fi
    fi
  done
  if [ "$conflict" = 1 ];then sleep 30;continue;fi
  export EVA_BACKEND_PIDFILE="$RUNROOT/backend.pid"
  export EVA_BACKEND_WATCHDOG_PIDFILE="$RUNROOT/backend-watchdog.pid"
  export EVA_BACKEND_STOP_FLAG="$RUNROOT/backend-watchdog.stop"
  export EVA_BACKEND_LOG="$LOGROOT/backend.log"
  export EVA_BACKEND_WATCHDOG_LOG="$LOGROOT/backend-watchdog.log"
  if [ -z "$(port_pid 8000)" ];then
    log 'Starting backend';"$ROOT/scripts/start-backend.sh" || log 'Backend startup failed'
  fi
  if [ -n "$(port_pid 8000)" ];then
    DRAMA_WORKER_LOG="$LOGROOT/drama-worker.log" "$ROOT/scripts/start-drama-worker.sh" || log 'Drama worker start failed'
  fi
  if [ -z "$(port_pid 5173)" ];then
    log 'Starting frontend'
    ( cd "$ROOT/frontend" && nohup "$ROOT/frontend/node_modules/.bin/vite" --host 0.0.0.0 --port 5173 --strictPort >>"$LOGROOT/frontend.log" 2>&1 < /dev/null & )
  fi
  api="$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:8000/api/health/ready || true)"
  front="$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:5173/ || true)"
  if [ "$api" = 200 ] && [ "$front" = 200 ];then sleep 30
  else log "Readiness backend=$api frontend=$front; checking again";sleep 15;fi
done
