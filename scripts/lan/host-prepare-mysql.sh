#!/bin/bash
# 管理员本机：开放 MySQL 给局域网，并生成「同事用」配置包
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib-common.sh
source "$HERE/lib-common.sh"
ROOT="$(lan_project_root)"
cd "$ROOT"

lan_say "EvaDance - 管理员: 准备局域网数据库"
lan_bootstrap_path

IP="$(lan_default_ip)"
lan_ok "检测到本机局域网 IP: $IP"

# 读本机 .env 里的库名密码作默认（勿把 MYSQL_USER 误当成系统 USER）
lan_load_env_file "$ROOT/.env"
# 防止 .env 里若误写 USER= 影响后续 brew/sudo
export USER="$(id -un)"
DB_NAME="${MYSQL_DATABASE:-tool_platform}"
ROOT_USER="${MYSQL_USER:-root}"
ROOT_PASS="${MYSQL_PASSWORD:-}"
LAN_USER="evadance_lan"
LAN_PASS=""

echo ""
echo "将创建局域网只读/读写账号，供同事电脑上的 EvaDance 连接本机 MySQL。"
echo "同事电脑只跑应用，数据库仍在你这台 Mac 上。"
echo ""

if ! lan_confirm "EvaDance 管理员" "本机 IP: $IP

将:
1) 尝试开放 MySQL 局域网访问
2) 创建账号 $LAN_USER
3) 生成发给同事的配置文件夹

请确认本机 MySQL 已在运行，并准备好 root 密码。
继续?"; then
  lan_msg "EvaDance" "已取消。"
  exit 0
fi

LAN_PASS="$(lan_ask "局域网数据库密码" "请为同事账号设置一个密码（请牢记，要发给同事）：" "EvaDanceLan2026")"
if [ -z "$LAN_PASS" ]; then
  lan_msg "EvaDance" "未输入密码，已取消。"
  exit 1
fi

ROOT_PASS_IN="$(lan_ask "MySQL root 密码" "请输入本机 MySQL root 密码（用于创建账号）：" "${ROOT_PASS}")"
ROOT_PASS="${ROOT_PASS_IN:-$ROOT_PASS}"

mysql_cmd() {
  if lan_have mysql; then
    if [ -n "$ROOT_PASS" ]; then
      mysql -h 127.0.0.1 -P "${MYSQL_PORT:-3306}" -u "$ROOT_USER" -p"$ROOT_PASS" "$@"
    else
      mysql -h 127.0.0.1 -P "${MYSQL_PORT:-3306}" -u "$ROOT_USER" "$@"
    fi
  else
    return 127
  fi
}

if ! lan_have mysql; then
  lan_warn "未找到 mysql 客户端。尝试用 Homebrew 安装 mysql-client ..."
  lan_ensure_brew || exit 1
  lan_brew_install mysql-client || lan_brew_install mysql || true
  export PATH="/opt/homebrew/opt/mysql-client/bin:/usr/local/opt/mysql-client/bin:$PATH"
fi

if ! lan_have mysql; then
  lan_err "仍无 mysql 命令。请先在本机装好 MySQL，或把 mysql 加到 PATH。"
  lan_msg "EvaDance" "未找到 mysql 命令。请先安装并启动 MySQL 后再运行本脚本。"
  exit 1
fi

lan_say "创建/更新局域网账号 $LAN_USER"
# SQL 字符串转义：单引号翻倍
sql_escape() { printf '%s' "$1" | sed "s/'/''/g"; }
EU="$(sql_escape "$LAN_USER")"
EP="$(sql_escape "$LAN_PASS")"
ED="$(sql_escape "$DB_NAME")"

SQL=$(cat <<SQL
CREATE DATABASE IF NOT EXISTS \`$DB_NAME\` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS '$EU'@'%' IDENTIFIED BY '$EP';
CREATE USER IF NOT EXISTS '$EU'@'localhost' IDENTIFIED BY '$EP';
ALTER USER '$EU'@'%' IDENTIFIED BY '$EP';
ALTER USER '$EU'@'localhost' IDENTIFIED BY '$EP';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$EU'@'%';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$EU'@'localhost';
FLUSH PRIVILEGES;
SQL
)

if ! echo "$SQL" | mysql_cmd 2>"/tmp/evadance-lan-mysql-err.txt"; then
  # MySQL 5.7 兼容
  SQL2=$(cat <<SQL
CREATE DATABASE IF NOT EXISTS \`$DB_NAME\` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$EU'@'%' IDENTIFIED BY '$EP';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$EU'@'localhost' IDENTIFIED BY '$EP';
FLUSH PRIVILEGES;
SQL
)
  if ! echo "$SQL2" | mysql_cmd 2>>"/tmp/evadance-lan-mysql-err.txt"; then
    lan_err "执行 SQL 失败。请检查 root 密码 / MySQL 是否启动。"
    echo "---- 错误摘要 ----"
    tail -20 /tmp/evadance-lan-mysql-err.txt || true
    lan_msg "EvaDance" "创建数据库账号失败。请确认 MySQL 已启动，且 root 密码正确。详情见终端。"
    exit 1
  fi
fi
lan_ok "数据库账号已就绪：$LAN_USER @ $DB_NAME"

# 尝试提示 bind-address（无法自动改所有安装形态，给说明）
lan_warn "若同事仍连不上：请检查 MySQL 配置 bind-address=0.0.0.0，并允许防火墙 3306。"

OUT="$ROOT/dist/lan-client-pack"
mkdir -p "$OUT"
cat > "$OUT/client.env" <<EOF
# 由管理员 $(date '+%Y-%m-%d %H:%M') 生成 — 发给同事，勿提交到公开仓库
# 同事电脑用「一键安装」会自动读这个文件

EVA_ENV=development
MYSQL_HOST=$IP
MYSQL_PORT=${MYSQL_PORT:-3306}
MYSQL_USER=$LAN_USER
MYSQL_PASSWORD=$LAN_PASS
MYSQL_DATABASE=$DB_NAME

# 共用中心库时不要重置管理员密码
EVA_ADMIN_RESET_PASSWORD=0
EVA_COOKIE_SECURE=0

# 视频审核：每人本机算力 + 共用配置（Key 在库里）
VIDEO_REVIEW_OPEN_ACCESS=1
VIDEO_REVIEW_MAX_CONCURRENT=4
EOF

cat > "$OUT/给同事的说明.txt" <<EOF
EvaDance 局域网客户端（每人电脑跑应用，数据库在管理员电脑）

【管理员电脑必须】
1. 本机一直开机，MySQL 一直开着
2. 与同事同一 Wi‑Fi / 局域网
3. 本机 IP 当前为：$IP
   （若 IP 变了，管理员需重新运行「准备局域网数据库」）

【同事怎么做】
1. 拿到完整 EvaDance 项目文件夹（或从 Git 拉取）
2. 把本文件夹里的 client.env 复制到项目根目录，改名为：
   覆盖或合并进 .env
   （推荐：双击项目里的「同事」一键安装.command，按提示操作）
3. 安装完成后，双击「同事」启动 EvaDance.command
4. 浏览器打开 http://127.0.0.1:5173 使用

【连接信息】（也可手工填写）
数据库地址：$IP
端口：${MYSQL_PORT:-3306}
用户：$LAN_USER
密码：$LAN_PASS
库名：$DB_NAME

【注意】
- 视频文件上传在各自电脑本地，不会自动汇总到管理员电脑
- 账号与审核配置在共享数据库中，大家看到同一套登录账号体系
EOF

lan_ok "已生成发放包：$OUT"
echo ""
echo "  请把整个 EvaDance 项目（含 dist/lan-client-pack/client.env）发给同事，"
echo "  或至少把 client.env 放到同事项目根目录后再让其双击「一键安装」。"
echo ""

lan_msg "EvaDance" "准备完成！

本机 IP：$IP
账号：$LAN_USER
发放包：
$OUT

请把项目（或至少 client.env）发给同事，
让他们双击「同事」一键安装.command。"

# 打开发放包文件夹
open "$OUT" 2>/dev/null || true
