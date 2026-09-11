#!/bin/bash
# 安装/卸载 macOS LaunchAgent（登录保活）
# 说明：项目若在移动硬盘上，launchd 默认可能无「可移动卷宗」权限而失败（exit 126）。
# 此时请改用：./scripts/start-backend.sh（独立 session 守护），或给 /bin/bash 开「完全磁盘访问/可移动卷宗」。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.evadance.backend-watchdog"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
SUPPORT="$HOME/Library/Application Support/EvaDance"
WRAPPER="$SUPPORT/backend-watchdog-launch.sh"
LOG_OUT="/tmp/evadance-backend-watchdog.launchd.out.log"
LOG_ERR="/tmp/evadance-backend-watchdog.launchd.err.log"

usage() {
  echo "Usage: $0 install|uninstall|status"
  exit 1
}

cmd="${1:-}"
case "$cmd" in
  install)
    chmod +x "$ROOT/scripts/backend-watchdog.sh" "$ROOT/scripts/start-backend.sh" "$ROOT/scripts/stop-backend.sh"
    mkdir -p "$SUPPORT" "$HOME/Library/LaunchAgents"
    "$ROOT/scripts/stop-backend.sh" 2>/dev/null || true

    # 包装脚本放在用户目录，避免 launchd WorkingDirectory 直接落在移动盘
    cat >"$WRAPPER" <<EOF
#!/bin/bash
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
export EVA_BACKEND_RELOAD=0
ROOT="${ROOT}"
cd "\$HOME" || true
if [ ! -x "\$ROOT/scripts/backend-watchdog.sh" ]; then
  echo "EvaDance root not available: \$ROOT" >&2
  sleep 30
  exit 1
fi
exec /bin/bash "\$ROOT/scripts/backend-watchdog.sh"
EOF
    chmod +x "$WRAPPER"

    cat >"$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${WRAPPER}</string>
  </array>
  <key>WorkingDirectory</key>
  <string>${HOME}</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>10</integer>
  <key>StandardOutPath</key>
  <string>${LOG_OUT}</string>
  <key>StandardErrorPath</key>
  <string>${LOG_ERR}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    <key>EVA_BACKEND_RELOAD</key>
    <string>0</string>
    <key>HOME</key>
    <string>${HOME}</string>
  </dict>
</dict>
</plist>
EOF
    launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
    launchctl bootstrap "gui/$(id -u)" "$PLIST"
    launchctl enable "gui/$(id -u)/${LABEL}" 2>/dev/null || true
    launchctl kickstart -k "gui/$(id -u)/${LABEL}" 2>/dev/null || true

    echo "Installed LaunchAgent: $PLIST"
    echo "Wrapper: $WRAPPER"
    ok=0
    for i in $(seq 1 25); do
      if curl -sf -m 3 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
        ok=1
        break
      fi
      sleep 1
    done
    if [ "$ok" -eq 1 ]; then
      echo "LaunchAgent OK — health up"
    else
      echo "WARNING: LaunchAgent 未能拉起后端（常见于移动硬盘权限）。"
      echo "请改用: $ROOT/scripts/start-backend.sh"
      echo "或在 系统设置 → 隐私与安全性 → 完全磁盘访问权限 中允许 /bin/bash"
      tail -20 "$LOG_ERR" 2>/dev/null || true
      exit 1
    fi
    ;;
  uninstall)
    launchctl bootout "gui/$(id -u)/${LABEL}" 2>/dev/null || true
    rm -f "$PLIST"
    "$ROOT/scripts/stop-backend.sh" 2>/dev/null || true
    echo "Uninstalled LaunchAgent ${LABEL}"
    ;;
  status)
    launchctl print "gui/$(id -u)/${LABEL}" 2>&1 | head -40 || echo "not loaded"
    curl -sf -m 3 http://127.0.0.1:8000/api/health && echo || echo "health: down"
    ;;
  *)
    usage
    ;;
esac
