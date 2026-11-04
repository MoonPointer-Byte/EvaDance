#!/bin/bash
# System LaunchDaemon running as apple; never starts a second MySQL instance.
set -euo pipefail
export HOME=/Users/apple PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin
MYSQL_DIR=/opt/homebrew/var/mysql
MYSQL_SAFE=/opt/homebrew/opt/mysql/bin/mysqld_safe
log(){ printf '[%s] %s\n' "$(date '+%F %T')" "$*"; }
[ -x "$MYSQL_SAFE" ] && [ -d "$MYSQL_DIR" ] || { log 'MySQL installation/data missing'; exit 2; }
while :;do
  if lsof -nP -iTCP:3306 -sTCP:LISTEN >/dev/null 2>&1;then
    sleep 15;continue
  fi
  log 'No MySQL listener; launching mysqld_safe as apple'
  "$MYSQL_SAFE" --datadir="$MYSQL_DIR" || log 'MySQL exited; will retry'
  sleep 15
done
