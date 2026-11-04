#!/bin/bash
# One-time privileged install, intended for an agreed maintenance window.
# Does NOT restart the current MySQL instance, kill EVA, or reboot the Mac.
set -euo pipefail
if [ "$EUID" -ne 0 ]; then
  echo 'Please run once from Mac mini Terminal as administrator: sudo /bin/bash scripts/macmini/install-unattended-daemons.sh'
  exit 2
fi
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
BASE='/Library/Application Support/EvaDance'
DEST='/Library/LaunchDaemons'
OWNER='apple'
test -x "$REPO/scripts/start-backend.sh" || { echo 'Not an EVA checkout';exit 3; }
test -f "$REPO/.env" || { echo 'Missing production .env';exit 3; }
test -L "$REPO/data" || { echo 'Missing production data symlink';exit 3; }
test -d '/Volumes/1T移动硬盘' || { echo 'External disk not mounted';exit 3; }
SHA="$(git -C "$REPO" rev-parse HEAD)"
for name in com.evadance.mysql com.evadance.eva;do
  if launchctl print "system/$name" >/dev/null 2>&1;then
    echo "Already installed: $name. Use a separate, tested upgrade procedure."
    exit 4
  fi
done
install -d -m 755 -o root -g wheel "$BASE"
install -m 755 -o root -g wheel "$REPO/scripts/macmini/boot-mysql.sh" "$BASE/boot-mysql.sh"
install -m 755 -o root -g wheel "$REPO/scripts/macmini/boot-eva.sh" "$BASE/boot-eva.sh"
{
  printf 'EVA_PROJECT_ROOT=%q\n' "$REPO"
  printf 'EVA_EXPECTED_SHA=%q\n' "$SHA"
} > "$BASE/production.conf"
chown root:wheel "$BASE/production.conf"
chmod 644 "$BASE/production.conf"
install -d -m 755 -o "$OWNER" -g staff "/Users/$OWNER/Library/Logs/EvaDance"
install -d -m 700 -o "$OWNER" -g staff "/Users/$OWNER/Library/Application Support/EvaDance/run"
for name in com.evadance.mysql com.evadance.eva;do
  install -m 644 -o root -g wheel "$REPO/scripts/macmini/$name.plist" "$DEST/$name.plist"
  plutil -lint "$DEST/$name.plist"
done
# The boot-mysql wrapper observes an existing listener and never starts a second server.
launchctl bootstrap system "$DEST/com.evadance.mysql.plist"
launchctl bootstrap system "$DEST/com.evadance.eva.plist"
echo 'Both LaunchDaemons installed. Current services were not restarted.'
echo 'Remaining maintenance checks: retire user mysql LaunchAgent, validate cold boot before login, disk mounting, and XMP singleton.'
