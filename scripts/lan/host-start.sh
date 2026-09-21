#!/bin/bash
# 管理员本机：启动前后端（数据库用本机 .env，通常 127.0.0.1）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib-common.sh
source "$HERE/lib-common.sh"
ROOT="$(lan_project_root)"
cd "$ROOT"
lan_bootstrap_path

lan_say "EvaDance - 启动 (管理员本机)"

if [ ! -x "$ROOT/.venv/bin/python" ]; then
  lan_msg "EvaDance" "本机还没有 Python 虚拟环境。

请先在项目目录正常装好依赖（或先跑一遍同事一键安装），再启动。"
  exit 1
fi
if [ ! -f "$ROOT/.env" ]; then
  lan_msg "EvaDance" "缺少 .env。

请复制 .env.example 为 .env，填好本机 MySQL 后再启动。"
  exit 1
fi

lan_load_env_file "$ROOT/.env"
# 防止 .env 误写 USER= 影响系统
export USER="$(id -un)"
echo "  数据库：${MYSQL_USER:-?}@${MYSQL_HOST:-127.0.0.1}:${MYSQL_PORT:-3306}/${MYSQL_DATABASE:-?}"

if ! "$ROOT/.venv/bin/python" - <<'PY'
import os, sys
from pathlib import Path
try:
    import pymysql
except ImportError:
    sys.exit(0)
for line in Path(".env").read_text().splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        os.environ[k.strip()] = v.strip()
try:
    pymysql.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ.get("MYSQL_USER", "root"),
        password=os.environ.get("MYSQL_PASSWORD", "") or "",
        database=os.environ.get("MYSQL_DATABASE", "tool_platform"),
        connect_timeout=5,
    ).close()
except Exception as e:
    print(e)
    sys.exit(1)
PY
then
  lan_err "连不上本机 MySQL。请先启动 MySQL，并确认 .env 里账号密码正确。"
  lan_msg "EvaDance" "连不上本机数据库。

请确认：
• MySQL 已启动
• .env 里 MYSQL_HOST / 用户 / 密码正确
• 若刚改过配置，保存后再试"
  exit 1
fi
lan_ok "数据库可达"

chmod +x "$ROOT/scripts/start-backend.sh" "$ROOT/scripts/stop-backend.sh" 2>/dev/null || true

lan_say "启动后端"
"$ROOT/scripts/start-backend.sh"

lan_say "启动前端（局域网可访问 :5173）"
cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  npm install
fi

mkdir -p /tmp
# 必须 0.0.0.0，同事才能用 http://本机IP:5173；127.0.0.1 只会本机可开
nohup npm run dev -- --host 0.0.0.0 --port 5173 \
  >/tmp/evadance-lan-frontend.log 2>&1 &
echo $! >/tmp/evadance-lan-frontend.pid
# 兼容旧 pid 文件名
echo $! >/tmp/evadance-frontend.pid

ok=0
for _ in $(seq 1 45); do
  if curl -sf -o /dev/null http://127.0.0.1:5173/; then
    ok=1
    break
  fi
  sleep 1
done

IP="$(lan_default_ip 2>/dev/null || true)"
if [ "$ok" -eq 1 ]; then
  lan_ok "前端已就绪"
  open "http://127.0.0.1:5173" 2>/dev/null || true
  lan_msg "EvaDance" "管理员本机已启动（局域网可访问）！

本机：http://127.0.0.1:5173
同事网页：http://${IP:-<本机IP>}:5173
同事插件：http://${IP:-<本机IP>}:8000

请保持本机开机，且 MySQL 一直开着。
停止请双击「管理员」停止EvaDance.command"
else
  lan_err "前端启动超时，请看 /tmp/evadance-lan-frontend.log"
  lan_msg "EvaDance" "前端启动较慢或失败。日志：
/tmp/evadance-lan-frontend.log"
  exit 1
fi
