#!/bin/bash
# 强制 UTF-8，避免双击 .command 时中文乱码
export LANG=zh_CN.UTF-8
export LC_ALL=zh_CN.UTF-8
cd "$(dirname "$0")" || exit 1
chmod +x "scripts/lan/client-install.sh" "scripts/lan/lib-common.sh" 2>/dev/null || true
exec /bin/bash "scripts/lan/client-install.sh"
