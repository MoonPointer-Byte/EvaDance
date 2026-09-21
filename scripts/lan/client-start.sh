#!/bin/bash
# 同事电脑：启动本机 EvaDance（连管理员中心库）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib-common.sh
source "$HERE/lib-common.sh"
ROOT="$(lan_project_root)"
cd "$ROOT"
lan_bootstrap_path

lan_say "EvaDance - 启动 (客户端)"

if [ ! -x "$ROOT/.venv/bin/python" ]; then
  lan_msg "EvaDance" "尚未安装。请先双击「同事」一键安装.command"
  exit 1
fi
if [ ! -f "$ROOT/.env" ]; then
  lan_msg "EvaDance" "缺少 .env。请先双击「同事」一键安装.command"
  exit 1
fi

# PATH
if [ -x /opt/homebrew/bin/brew ]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
elif [ -x /usr/local/bin/brew ]; then
  eval "$(/usr/local/bin/brew shellenv)"
fi

lan_load_env_file "$ROOT/.env"
echo "  数据库：${MYSQL_USER:-?}@${MYSQL_HOST:-?}:${MYSQL_PORT:-3306}/${MYSQL_DATABASE:-?}"

# 快速测库
if ! "$ROOT/.venv/bin/python" - <<'PY'
import os, sys
from pathlib import Path
try:
    import pymysql
except ImportError:
    sys.exit(0)
for line in Path(".env").read_text().splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k,v=line.split("=",1); os.environ[k.strip()]=v.strip()
try:
    pymysql.connect(
        host=os.environ.get("MYSQL_HOST","127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT","3306")),
        user=os.environ.get("MYSQL_USER","root"),
        password=os.environ.get("MYSQL_PASSWORD","") or "",
        database=os.environ.get("MYSQL_DATABASE","tool_platform"),
        connect_timeout=5,
    ).close()
except Exception as e:
    print(e)
    sys.exit(1)
PY
then
  lan_err "连不上管理员数据库。请确认管理员电脑开机且 MySQL 在跑。"
  lan_msg "EvaDance" "连不上管理员数据库。

请确认：
• 管理员电脑已开机
• MySQL 在运行
• 你们在同一 Wi‑Fi
• IP 没变（变了需重新要 client.env）"
  exit 1
fi
lan_ok "数据库可达"

chmod +x "$ROOT/scripts/start-backend.sh" "$ROOT/scripts/stop-backend.sh" 2>/dev/null || true

lan_say "启动后端"
"$ROOT/scripts/start-backend.sh"

lan_say "启动前端（本机 http://127.0.0.1:5173 ）"
cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  npm install
fi

# 后台写日志，并打开浏览器
mkdir -p /tmp
nohup npm run dev -- --host 127.0.0.1 --port 5173 \
  >/tmp/evadance-lan-frontend.log 2>&1 &
echo $! >/tmp/evadance-lan-frontend.pid

ok=0
for i in $(seq 1 45); do
  if curl -sf -o /dev/null http://127.0.0.1:5173/; then
    ok=1
    break
  fi
  sleep 1
done

if [ "$ok" -eq 1 ]; then
  lan_ok "前端已就绪"
  open "http://127.0.0.1:5173" 2>/dev/null || true
  lan_msg "EvaDance" "已启动！

浏览器应已打开：
http://127.0.0.1:5173

使用管理员同一套账号登录即可。
视频审核在本机计算，账号数据在管理员数据库。

停止请双击「同事」停止 EvaDance.command"
else
  lan_err "前端启动超时，请看 /tmp/evadance-lan-frontend.log"
  lan_msg "EvaDance" "前端启动较慢或失败。请打开终端查看日志：
/tmp/evadance-lan-frontend.log"
  exit 1
fi
