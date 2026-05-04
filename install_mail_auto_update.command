#!/bin/zsh
set -euo pipefail

PROJECT_ROOT="/Users/renkehuai/Projects/sales-dashboard"
STATE_DIR="/Users/renkehuai/LocalData/sales-dashboard/state"
PYTHON_BIN="$(command -v python3)"
SCRIPT_PATH="$PROJECT_ROOT/sales_system/process_mail_auto_update.py"
PLIST="$HOME/Library/LaunchAgents/com.renkehuai.sales-mail-auto-update.plist"
LABEL="com.renkehuai.sales-mail-auto-update"

mkdir -p "$STATE_DIR" "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$LABEL</string>
<key>WorkingDirectory</key><string>$PROJECT_ROOT</string>
<key>ProgramArguments</key><array>
<string>$PYTHON_BIN</string><string>$SCRIPT_PATH</string>
</array>
<key>StartInterval</key><integer>300</integer>
<key>RunAtLoad</key><true/>
<key>StandardOutPath</key><string>$STATE_DIR/mail_auto_update.log</string>
<key>StandardErrorPath</key><string>$STATE_DIR/mail_auto_update.log</string>
</dict></plist>
PLIST

launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl kickstart -k "gui/$(id -u)/$LABEL"

echo "邮件自动更新已启用（每 5 分钟检查一次收件箱）"
