#!/bin/bash
# EvaDance Apple Silicon offline installer - requires no Brew, npm or PyPI.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"  # macOS double-click launches Terminal from an arbitrary CWD
umask 077
mkdir -p "$ROOT/.runtime"
LOG="$ROOT/.runtime/install.log"
exec > >(tee -a "$LOG") 2>&1
echo "EvaDance 离线客户端安装 · $(date '+%F %T')"
if [ "$(uname -s)" != Darwin ] || [ "$(uname -m)" != arm64 ]; then
  echo "此包仅适用于 Apple Silicon Mac（arm64）；不会安装到 Intel/Windows。"
  exit 2
fi
PY="$ROOT/runtime/python/bin/python3.11"
NODE="$ROOT/runtime/node/bin/node"
test -x "$PY" && test -x "$NODE" || { echo "安装包运行时不完整"; exit 3; }
test -s "$ROOT/requirements.txt" && test -d "$ROOT/runtime/wheelhouse"
test -d "$ROOT/frontend/node_modules"
test -x "$ROOT/vendor/ffmpeg/arm64/ffmpeg"
test -x "$ROOT/vendor/ffmpeg/arm64/ffprobe"
export PATH="$ROOT/runtime/node/bin:$ROOT/vendor/ffmpeg/arm64:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
echo "Python: $("$PY" --version 2>&1)"
echo "Node: $("$NODE" --version)"
echo "FFmpeg: $("$ROOT/vendor/ffmpeg/arm64/ffmpeg" -version | head -1)"
if [ ! -f "$ROOT/.env" ]; then
  if [ -f "$ROOT/client.env" ]; then
    cp "$ROOT/client.env" "$ROOT/.env"
    echo "已读取本机提供的 client.env（安装包内不包含凭据）。"
  else
    echo "首次安装需要管理员提供 Mac mini 数据库连接信息。"
    read -r -p "Mac mini 内网 IP: " EVA_INSTALL_HOST
    read -r -p "数据库端口 [3306]: " EVA_INSTALL_PORT
    read -r -p "数据库用户: " EVA_INSTALL_USER
    read -r -s -p "数据库密码（不会显示）: " EVA_INSTALL_PASSWORD
    echo
    read -r -p "数据库名称 [tool_platform]: " EVA_INSTALL_DATABASE
    export EVA_INSTALL_HOST EVA_INSTALL_PORT EVA_INSTALL_USER EVA_INSTALL_PASSWORD EVA_INSTALL_DATABASE
    "$PY" - "$ROOT/.env" <<'PYCONF'
import json, os, sys
from pathlib import Path
fields = {
    "MYSQL_HOST": os.environ.get("EVA_INSTALL_HOST", "").strip(),
    "MYSQL_PORT": os.environ.get("EVA_INSTALL_PORT", "").strip() or "3306",
    "MYSQL_USER": os.environ.get("EVA_INSTALL_USER", "").strip(),
    "MYSQL_PASSWORD": os.environ.get("EVA_INSTALL_PASSWORD", ""),
    "MYSQL_DATABASE": os.environ.get("EVA_INSTALL_DATABASE", "").strip() or "tool_platform",
}
if not all([fields["MYSQL_HOST"], fields["MYSQL_USER"], fields["MYSQL_PASSWORD"]]):
    raise SystemExit("缺少数据库连接信息，安装终止")
Path(sys.argv[1]).write_text(
    "\n".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k,v in fields.items()) + "\n",
    encoding="utf-8")
PYCONF
    unset EVA_INSTALL_PASSWORD EVA_INSTALL_HOST EVA_INSTALL_PORT EVA_INSTALL_USER EVA_INSTALL_DATABASE
  fi
fi
chmod 600 "$ROOT/.env"
# Force client-only settings, even if an older client.env carries server flags.
"$PY" - "$ROOT/.env" <<'PYFLAGS'
from pathlib import Path
import sys
p=Path(sys.argv[1])
flags={
    "EVA_ENV":"development",
    "EVA_COOKIE_SECURE":"0",
    "EVA_ADMIN_RESET_PASSWORD":"0",
    "EVA_XMP_CENTRAL_SYNC_OWNER":"0",
    "EVA_XMP_LEGACY_SINGLE_OWNER":"0",
    "XMP_SERVICE_MODE":"client",
    "XMP_SYNC_SCHEDULE_ENABLED":"0",
    "XMP_CENTRAL_SYNC_BASE_URL":"",
    "XMP_METADATA_BROKER_URL":"",
    "XMP_BROKER_CA_FILE":"",
    "EVA_REVIEW_BATCH_DISPATCHER":"0",
    "DRAMA_WORKER_ENABLED":"0",
    "VIDEO_REVIEW_DETACHED_RUNNER":"1",
    "VIDEO_REVIEW_OPEN_ACCESS":"0",
}
existing=p.read_text(encoding="utf-8").splitlines()
preserved=[line for line in existing if not (line.strip() and not line.lstrip().startswith("#") and
    "=" in line and line.split("=",1)[0].strip() in flags)]
p.write_text("\n".join(preserved+[f"{k}={v}" for k,v in flags.items()])+"\n",encoding="utf-8")
p.chmod(0o600)
PYFLAGS
echo "安装 Python 离线依赖……"
if [ ! -x "$ROOT/.venv/bin/python" ]; then
  "$PY" -m venv "$ROOT/.venv"
fi
"$ROOT/.venv/bin/python" -m pip install --no-index --only-binary=:all: \
  --find-links "$ROOT/runtime/wheelhouse" -r "$ROOT/requirements.txt"
"$ROOT/.venv/bin/python" -m pip check
# A packed, IT-approved broker profile is non-secret and can be preinstalled.
# Never silently substitute HTTP or an unverified certificate for colleague cookies.
if [ -f "$ROOT/broker-profile.json" ]; then
  echo "验证中央 XMP Broker（DNS/CA/HTTPS/readiness）……"
  "$ROOT/.venv/bin/python" -m tools.eva_updater.acceptance.install_broker_profile --root "$ROOT" || {
    echo "中央 Broker 未通过验收，未写入 Broker 双地址；数据库连接配置仍在本机。"
    exit 2
  }
else
  echo "提醒：没有经验证的 Broker profile；XMP 手动同步尚不可用。"
fi
echo "环境已准备完成，不依赖 Homebrew、在线 pip 或 npm。"
echo "日志：$LOG"
if [ "${EVA_OFFLINE_INSTALL_ONLY:-0}" = "1" ]; then
  echo "安装依赖测试模式：不启动服务。"
  exit 0
fi
exec /bin/bash "$ROOT/installer/offline-start.sh"