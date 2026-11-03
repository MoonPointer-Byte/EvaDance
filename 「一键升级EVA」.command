#!/bin/bash
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
export LANG="${LANG:-zh_CN.UTF-8}" PYTHONIOENCODING=utf-8
PY=""
for candidate in python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)'; then
    PY="$candidate"; break
  fi
done
if [ -z "$PY" ]; then
  echo "未找到 Python 3.9+ 升级助手运行环境。请管理员协助安装；不会自动安装系统软件。"
  read -r -p "按回车关闭..." answer
  exit 1
fi
if [ -f "$HERE/updater/cli.py" ]; then
  "$PY" "$HERE/updater/cli.py" upgrade --bundle "$HERE" "$@"
else
  "$PY" "$HERE/tools/eva_updater/cli.py" upgrade "$@"
fi
status=$?
echo ""
read -r -p "按回车关闭窗口..." answer
exit "$status"
