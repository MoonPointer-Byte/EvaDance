#!/bin/bash
# 启动前后端 + Cloudflare 临时隧道，供外网预览
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p "$ROOT/tools" /tmp

export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy || true

PYTHON="${ROOT}/.venv/bin/python"
CF="${ROOT}/tools/cloudflared"
if [ ! -x "$CF" ]; then
  echo "缺少 $CF，请先下载 cloudflared"
  exit 1
fi

# 清理旧前端/隧道进程；后端与 Worker 由统一入口复用，不因前端重启而停止。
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
sleep 1

echo "[1/3] backend :8000 + Drama Worker"
chmod +x "$ROOT/scripts/start-services.sh" "$ROOT/scripts/stop-services.sh" 2>/dev/null || true
"$ROOT/scripts/start-services.sh" public

echo "[2/3] frontend :5173"
cd "$ROOT/frontend"
nohup npm run dev -- --host 0.0.0.0 --port 5173 \
  > /tmp/evadance-frontend.log 2>&1 &
echo $! > /tmp/evadance-frontend.pid
cd "$ROOT"

# wait ready
for i in $(seq 1 30); do
  if curl -sf -o /dev/null http://127.0.0.1:8000/docs \
    && curl -sf -o /dev/null http://127.0.0.1:5173/; then
    break
  fi
  sleep 1
done
curl -sf -o /dev/null http://127.0.0.1:8000/docs || { echo "backend failed"; tail -20 /tmp/evadance-backend.log; exit 1; }
curl -sf -o /dev/null http://127.0.0.1:5173/ || { echo "frontend failed"; tail -20 /tmp/evadance-frontend.log; exit 1; }

echo "[3/3] cloudflared tunnel"
: > /tmp/evadance-tunnel.log
nohup "$CF" tunnel --url http://127.0.0.1:5173 --no-autoupdate \
  > /tmp/evadance-tunnel.log 2>&1 &
echo $! > /tmp/evadance-tunnel.pid

URL=""
for i in $(seq 1 40); do
  URL=$(grep -oE 'https://[a-zA-Z0-9.-]+\.trycloudflare\.com' /tmp/evadance-tunnel.log | head -1 || true)
  if [ -n "$URL" ]; then
    break
  fi
  sleep 1
done

echo ""
echo "=============================="
echo " Local:  http://127.0.0.1:5173"
echo " LAN:    http://$(ipconfig getifaddr en0 2>/dev/null || echo '<your-lan-ip>'):5173"
if [ -n "$URL" ]; then
  echo " Public: $URL"
  echo "$URL" > /tmp/evadance-public-url.txt
else
  echo " Public: (tunnel URL not ready yet — see /tmp/evadance-tunnel.log)"
fi
echo " Logs:   /tmp/evadance-{backend,frontend,tunnel}.log"
echo " Stop:   $ROOT/scripts/stop-public.sh"
echo "=============================="
