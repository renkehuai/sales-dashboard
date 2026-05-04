#!/bin/zsh
set -euo pipefail

PLIST="$HOME/Library/LaunchAgents/com.renkehuai.sales-mail-auto-update.plist"
LABEL="com.renkehuai.sales-mail-auto-update"

launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
rm -f "$PLIST"

echo "邮件自动更新已关闭"
