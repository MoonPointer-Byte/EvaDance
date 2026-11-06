#!/bin/bash
# 同事电脑：一键安装依赖并写入连接「管理员数据库」的配置
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib-common.sh
source "$HERE/lib-common.sh"
ROOT="$(lan_project_root)"
cd "$ROOT"
LOG="$ROOT/dist/lan-client-install.log"
mkdir -p "$ROOT/dist"
exec > >(tee -a "$LOG") 2>&1

lan_say "EvaDance - 同事电脑一键安装"
lan_bootstrap_path
echo "日志: $LOG"
echo "项目: $ROOT"

if ! lan_confirm "EvaDance 安装" "将在本机安装运行环境 (Homebrew / Python / Node / ffmpeg)，并连接管理员电脑上的数据库。

大约需要 10-30 分钟，期间可能要求输入开机密码。

继续安装?"; then
  lan_msg "EvaDance" "已取消安装。"
  exit 0
fi

# ---------- 找 client.env ----------
CLIENT_ENV=""
for cand in \
  "$ROOT/client.env" \
  "$ROOT/dist/lan-client-pack/client.env" \
  "$ROOT/.env.lan" \
  "$HOME/Downloads/client.env"
do
  if [ -f "$cand" ]; then
    CLIENT_ENV="$cand"
    break
  fi
done

if [ -z "$CLIENT_ENV" ]; then
  lan_warn "未找到 client.env，将弹窗请你填写管理员提供的连接信息。"
  # 勿用变量名 USER：会覆盖 macOS 登录名，导致 Homebrew/sudo 误判失败
  HOST="$(lan_ask "数据库地址" "管理员电脑的局域网 IP（client.env 里 MYSQL_HOST，例如 172.16.193.153）：" "")"
  PORT="$(lan_ask "数据库端口" "client.env 的 MYSQL_PORT，一般是 3306：" "3306")"
  DB_USER="$(lan_ask "数据库用户名" "client.env 的 MYSQL_USER（一般是 evadance_lan，不是 Mac 开机用户名）：" "evadance_lan")"
  PASS="$(lan_ask "数据库密码" "client.env 的 MYSQL_PASSWORD（管理员发给你的密码）：" "")"
  DB="$(lan_ask "数据库名" "client.env 的 MYSQL_DATABASE，一般是 tool_platform：" "tool_platform")"
  if [ -z "$HOST" ] || [ -z "$DB_USER" ] || [ -z "$PASS" ]; then
    lan_msg "EvaDance" "信息不完整，安装已取消。请向管理员索取 client.env 或完整连接信息。"
    exit 1
  fi
  mkdir -p "$ROOT/dist/lan-client-pack"
  CLIENT_ENV="$ROOT/dist/lan-client-pack/client.env"
  cat > "$CLIENT_ENV" <<EOF
EVA_ENV=development
MYSQL_HOST=$HOST
MYSQL_PORT=${PORT:-3306}
MYSQL_USER=$DB_USER
MYSQL_PASSWORD=$PASS
MYSQL_DATABASE=${DB:-tool_platform}
EVA_ADMIN_RESET_PASSWORD=0
EVA_COOKIE_SECURE=0
VIDEO_REVIEW_OPEN_ACCESS=1
VIDEO_REVIEW_MAX_CONCURRENT=4
EOF
fi

lan_ok "使用配置：$CLIENT_ENV"
lan_load_env_file "$CLIENT_ENV"
echo "  将连接 MySQL ${MYSQL_HOST:-?}:${MYSQL_PORT:-3306} / ${MYSQL_DATABASE:-tool_platform} 用户 ${MYSQL_USER:-?}"

# ---------- 系统依赖 ----------
lan_say "安装系统依赖"
lan_ensure_brew || exit 1
lan_brew_install python@3.12 || lan_brew_install python3 || true
lan_brew_install node
lan_brew_install ffmpeg

# 保证 python3 / npm 在 PATH
if [ -x /opt/homebrew/bin/python3 ]; then
  export PATH="/opt/homebrew/bin:$PATH"
elif [ -x /usr/local/bin/python3 ]; then
  export PATH="/usr/local/bin:$PATH"
fi

if ! lan_have python3; then
  lan_err "没有 python3"
  lan_msg "EvaDance" "未找到 Python3，安装失败。"
  exit 1
fi
if ! lan_have npm; then
  lan_err "没有 npm"
  lan_msg "EvaDance" "未找到 Node/npm，安装失败。"
  exit 1
fi
lan_ok "python3=$(command -v python3)  $($(command -v python3) --version 2>&1)"
lan_ok "npm=$(command -v npm)  $(npm --version 2>&1)"

# ---------- Python venv ----------
lan_say "安装 Python 依赖"
if [ ! -d "$ROOT/.venv" ]; then
  python3 -m venv "$ROOT/.venv"
fi
# shellcheck disable=SC1091
source "$ROOT/.venv/bin/activate"
pip install -U pip wheel setuptools
if [ -f "$ROOT/requirements.txt" ]; then
  pip install -r "$ROOT/requirements.txt"
else
  lan_err "缺少 requirements.txt"
  exit 1
fi
lan_ok "Python 依赖完成"

# ---------- 前端 ----------
lan_say "安装前端依赖"
cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  npm install
else
  npm install
fi
cd "$ROOT"
lan_ok "前端依赖完成"

# ---------- 写入 .env ----------
lan_say "写入本机 .env（连接管理员数据库）"
if [ -f "$ROOT/.env" ]; then
  cp "$ROOT/.env" "$ROOT/.env.bak.$(date +%Y%m%d%H%M%S)"
  lan_warn "已备份原 .env"
fi

# 以 example 为底，再用 client.env 覆盖关键项
if [ -f "$ROOT/.env.example" ]; then
  cp "$ROOT/.env.example" "$ROOT/.env"
else
  touch "$ROOT/.env"
fi

# 用 python 合并，避免破坏其它键
"$ROOT/.venv/bin/python" - "$CLIENT_ENV" "$ROOT/.env" <<'PY'
import sys
from pathlib import Path

client, dest = Path(sys.argv[1]), Path(sys.argv[2])

def parse(p: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not p.is_file():
        return out
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out

base = parse(dest)
over = parse(client)
base.update(over)
# 客户端强制项
base["EVA_ADMIN_RESET_PASSWORD"] = "0"
base["EVA_COOKIE_SECURE"] = "0"
base["XMP_SERVICE_MODE"] = "client"
base["EVA_XMP_CENTRAL_SYNC_OWNER"] = "0"
base["EVA_XMP_LEGACY_SINGLE_OWNER"] = "0"
base["XMP_SYNC_SCHEDULE_ENABLED"] = "0"
# Do not inherit a stale/unaudited broker URL or CA from client.env.
# The HTTPS profile gate below writes both URLs after verification.
for secretless_broker_setting in ("XMP_CENTRAL_SYNC_BASE_URL", "XMP_METADATA_BROKER_URL", "XMP_BROKER_CA_FILE"):
    base.pop(secretless_broker_setting, None)
base.setdefault("VIDEO_REVIEW_OPEN_ACCESS", "1")
base.setdefault("VIDEO_REVIEW_MAX_CONCURRENT", "4")

lines = ["# EvaDance 客户端配置（连接管理员中心库）— 由一键安装生成", ""]
for k in sorted(base.keys()):
    lines.append(f"{k}={base[k]}")
dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("wrote", dest)
PY

# 复制一份到根目录 client.env 方便下次
cp -f "$CLIENT_ENV" "$ROOT/client.env" 2>/dev/null || true

# 只接受公司批准的 Broker profile：DNS + CA 哈希 + HTTPS 健康检查
# 必须全部通过，才同时写入手动同步和素材查询地址；绝不回退 HTTP。
if [ -f "$ROOT/broker-profile.json" ]; then
  lan_say "验证中央 XMP Broker 的 DNS、CA 和 HTTPS 服务"
  if ! "$ROOT/.venv/bin/python" -m tools.eva_updater.acceptance.install_broker_profile --root "$ROOT"; then
    lan_err "中央 XMP Broker 未完成验收。配置未写入，请勿将此安装包当作可用的手动同步版本。"
    exit 1
  fi
else
  lan_warn "本包未包含已核验的中央 Broker 配置；普通模块可安装，但 XMP 手动同步暂不可用。"
fi

# ---------- 测数据库 ----------
lan_say "测试数据库连接"
if "$ROOT/.venv/bin/python" - <<'PY'
import os, sys
try:
    import pymysql
except ImportError:
    print("pymysql missing")
    sys.exit(2)
host=os.getenv("MYSQL_HOST","127.0.0.1")
port=int(os.getenv("MYSQL_PORT","3306") or 3306)
user=os.getenv("MYSQL_USER","root")
password=os.getenv("MYSQL_PASSWORD","") or ""
database=os.getenv("MYSQL_DATABASE","tool_platform")
# reload from .env
from pathlib import Path
for line in Path(".env").read_text().splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k,v=line.split("=",1); os.environ[k.strip()]=v.strip()
host=os.environ.get("MYSQL_HOST",host)
port=int(os.environ.get("MYSQL_PORT",port))
user=os.environ.get("MYSQL_USER",user)
password=os.environ.get("MYSQL_PASSWORD",password) or ""
database=os.environ.get("MYSQL_DATABASE",database)
print(f"connecting {user}@{host}:{port}/{database} ...")
conn=pymysql.connect(host=host,port=port,user=user,password=password,database=database,connect_timeout=8)
conn.close()
print("OK")
PY
then
  lan_ok "数据库连接成功"
else
  lan_err "数据库连不上。请确认：管理员电脑开机、MySQL 已开、IP/密码正确、同一 Wi‑Fi。"
  lan_msg "EvaDance" "依赖已装好，但数据库连不上。

请让管理员确认：
1) 电脑开机且 MySQL 运行
2) IP / 密码正确
3) 同一局域网

然后可再双击「一键安装」或直接「启动」。"
  # 不 exit 1，允许用户稍后启动
fi

# 可执行权限
chmod +x "$ROOT/scripts/lan/"*.sh "$ROOT/scripts/lan/"*.command 2>/dev/null || true
chmod +x "$ROOT/"「同事」*.command "$ROOT/"「管理员」*.command 2>/dev/null || true

lan_say "安装完成"
echo "  下一步：双击「同事」启动 EvaDance.command"
echo "  浏览器打开 http://127.0.0.1:5173"
lan_msg "EvaDance" "安装完成！

请双击「同事」启动 EvaDance.command
然后在浏览器打开：
http://127.0.0.1:5173

登录账号与管理员同一套（共享数据库）。"
