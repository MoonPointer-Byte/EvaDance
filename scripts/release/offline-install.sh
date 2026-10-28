#!/bin/bash
# Offline macOS arm64 installer. Never writes to Mac mini or to GitHub.
set -euo pipefail
BUNDLE="$1"; APP="$BUNDLE/app"; DEPS="$BUNDLE/deps"; RUNTIME="$BUNDLE/runtime"
say(){ echo "[EvaDance] $*"; }
fail(){ echo "[安装失败] $*" >&2;exit 1; }
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || fail "仅支持 M 系列 Mac"
[ -f "$DEPS/python-arm64.tar.gz" ] && [ -f "$APP/requirements.txt" ] || fail "缺少随包依赖"
mkdir -p "$RUNTIME"
if [ ! -x "$RUNTIME/python/bin/python3.12" ]; then
 say "解压 Python 3.12 运行时";tar -xzf "$DEPS/python-arm64.tar.gz" -C "$RUNTIME"
fi
PY="$RUNTIME/python/bin/python3.12"
[ -x "$PY" ] || fail "Python 运行时无法运行"
if [ ! -x "$RUNTIME/node-v22.23.4-darwin-arm64/bin/node" ]; then
 say "解压 Node 22 运行时";tar -xJf "$DEPS/node-arm64.tar.xz" -C "$RUNTIME"
fi
export PATH="$RUNTIME/node-v22.23.4-darwin-arm64/bin:$PATH"
if [ ! -x "$APP/.venv/bin/python" ];then "$PY" -m venv --copies "$APP/.venv";fi
say "离线安装 Python 依赖"
"$APP/.venv/bin/python" -m pip install --no-index --find-links="$DEPS/wheels" -r "$APP/requirements.txt" --disable-pip-version-check
mkdir -p "$APP/vendor/ffmpeg/arm64"
cp -f "$DEPS/ffmpeg" "$DEPS/ffprobe" "$APP/vendor/ffmpeg/arm64/"
chmod 755 "$APP/vendor/ffmpeg/arm64/"{ffmpeg,ffprobe}
"$APP/vendor/ffmpeg/arm64/ffmpeg" -version >/dev/null
"$APP/vendor/ffmpeg/arm64/ffprobe" -version >/dev/null
say "恢复 Node 命令入口（解决 ZIP 压缩丢失 npm 软链接问题）"
"$PY" - "$APP/frontend/node_modules" "$APP/scripts/release/npm-bin-links.json" <<'PY_RELINK'
import json, pathlib, sys
root=pathlib.Path(sys.argv[1]).resolve()
mapping=json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
for name,target in mapping.items():
    if pathlib.Path(name).name!=name or not isinstance(target,str):
        raise SystemExit("无效 Node 工具命令名")
    path=root/".bin"/name
    destination=(path.parent/target).resolve()
    if not destination.is_relative_to(root) or not destination.is_file():
        raise SystemExit(f"离线 Node 命令入口不存在: {name}")
    if path.is_symlink() and path.readlink()==pathlib.Path(target):
        continue
    if path.is_file() or path.is_symlink():
        path.unlink()
    path.symlink_to(target)
print(f"修复 {len(mapping)} 个 npm 工具入口")
PY_RELINK
[ -d "$APP/frontend/node_modules/vite" ] || fail "前端依赖不完整"
"$APP/.venv/bin/python" -c 'import fastapi,uvicorn,pymysql,openpyxl,av,langgraph;print("核心依赖检验通过")'
if [ ! -f "$APP/.env" ];then
 say "首次配置数据库。密码只存此电脑，不打进安装包"
 if [ -f "$BUNDLE/client.env" ];then
  SOURCE="$BUNDLE/client.env"
 else
  SOURCE=""
  read -r -p "数据库 IP: " HOST
  read -r -p "端口 [3306]: " PORT
  read -r -p "用户名 [evadance_lan]: " DBUSER
  read -r -s -p "密码（不显示）: " DBPASS;echo
  read -r -p "库名 [tool_platform]: " DBNAME
  export INSTALL_MYSQL_HOST="$HOST" INSTALL_MYSQL_PORT="${PORT:-3306}"
  export INSTALL_MYSQL_USER="${DBUSER:-evadance_lan}" INSTALL_MYSQL_PASSWORD="$DBPASS"
  export INSTALL_MYSQL_DATABASE="${DBNAME:-tool_platform}"
  unset DBPASS
 fi
 export EVA_CLIENT_CONFIG="$SOURCE" EVA_CONFIG_DEST="$APP/.env"
 "$PY" - <<'PY'
import os,shlex,pathlib
keys=("MYSQL_HOST","MYSQL_PORT","MYSQL_USER","MYSQL_PASSWORD","MYSQL_DATABASE")
values={}
src=os.environ["EVA_CLIENT_CONFIG"]
if src:
 for line in pathlib.Path(src).read_text().splitlines():
  if not line.strip() or line.lstrip().startswith("#") or "=" not in line:continue
  key,value=line.split("=",1);key=key.strip()
  if key in keys:values[key]=value.strip().strip("'").strip('"')
else:
 values={k:os.environ.get("INSTALL_"+k,"") for k in keys}
values.setdefault("MYSQL_PORT","3306");values.setdefault("MYSQL_DATABASE","tool_platform")
if not all(values.get(k) for k in ("MYSQL_HOST","MYSQL_USER","MYSQL_PASSWORD")):raise SystemExit("数据库配置缺少主机/用户/密码")
if not values["MYSQL_PORT"].isdigit():raise SystemExit("端口必须为数字")
values.update(EVA_ENV="development",EVA_ADMIN_RESET_PASSWORD="0",EVA_COOKIE_SECURE="0",
 VIDEO_REVIEW_OPEN_ACCESS="1",VIDEO_REVIEW_MAX_CONCURRENT="4",DRAMA_WORKER_ENABLED="0",
 XMP_SERVICE_MODE="client",XMP_SYNC_SCHEDULE_ENABLED="0")
dst=pathlib.Path(os.environ["EVA_CONFIG_DEST"])
dst.write_text("".join(k+"="+shlex.quote(v)+"\n" for k,v in values.items()))
dst.chmod(0o600)
print("配置已写入本机，不显示密码")
PY
 unset INSTALL_MYSQL_PASSWORD EVA_CONFIG_DEST EVA_CLIENT_CONFIG
else
 say "已有 .env，保留原设置，不覆盖"
fi
say "安装完成。请双击「启动 EVA.command」，再手动加载随包浏览器插件"
