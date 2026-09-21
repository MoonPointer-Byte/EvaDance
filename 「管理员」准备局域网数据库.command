#!/bin/bash
export LANG=zh_CN.UTF-8
export LC_ALL=zh_CN.UTF-8
cd "$(dirname "$0")" || exit 1
chmod +x "scripts/lan/host-prepare-mysql.sh" "scripts/lan/lib-common.sh" 2>/dev/null || true
exec /bin/bash "scripts/lan/host-prepare-mysql.sh"
