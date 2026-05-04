#!/bin/zsh
set -euo pipefail

PROJECT_ROOT="/Users/renkehuai/Projects/sales-dashboard"
PORT=8501
PYTHON_BIN="$(command -v python3)"
APP_PATH="/Users/renkehuai/Projects/sales-dashboard/sales_system/dashboard_app.py"
RUN_DAILY="/Users/renkehuai/Projects/sales-dashboard/sales_system/run_daily.py"
MAIL_PROCESSOR="/Users/renkehuai/Projects/sales-dashboard/sales_system/process_mail_inbox.py"
STATE_DIR="/Users/renkehuai/LocalData/sales-dashboard/state"
PLIST="$HOME/Library/LaunchAgents/com.renkehuai.sales-dashboard.plist"
LABEL="com.renkehuai.sales-dashboard"
LOG_FILE="$STATE_DIR/dashboard_streamlit.log"
STREAMLIT_CONFIG="$HOME/.streamlit/config.toml"

mkdir -p "$STATE_DIR" "$HOME/.streamlit" "$HOME/Library/LaunchAgents"
cat > "$STREAMLIT_CONFIG" <<'CFG'
[server]
fileWatcherType = "none"
CFG

write_plist() {
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$LABEL</string>
<key>WorkingDirectory</key><string>$PROJECT_ROOT</string>
<key>ProgramArguments</key><array>
<string>$PYTHON_BIN</string><string>-m</string><string>streamlit</string><string>run</string><string>$APP_PATH</string>
<string>--server.headless</string><string>true</string><string>--server.fileWatcherType</string><string>none</string><string>--server.port</string><string>$PORT</string>
</array>
<key>StandardOutPath</key><string>$LOG_FILE</string>
<key>StandardErrorPath</key><string>$LOG_FILE</string>
<key>RunAtLoad</key><false/>
<key>KeepAlive</key><true/>
</dict></plist>
PLIST
}

stop_service() {
  launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
  pkill -f "streamlit run $APP_PATH" >/dev/null 2>&1 || true
  sleep 1
}

start_service() {
  write_plist
  launchctl bootstrap "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || launchctl kickstart -k "gui/$(id -u)/$LABEL" >/dev/null 2>&1
  launchctl kickstart -k "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
}

wait_for_http() {
  local tries=${1:-12}
  for _ in $(seq 1 "$tries"); do
    if curl -fsS --max-time 2 "http://localhost:$PORT" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

open_browser() {
  osascript <<OSA >/dev/null 2>&1
try
  tell application "Safari"
    activate
    if (count of windows) is 0 then
      make new document
    end if
    repeat with w in windows
      set closingTabs to {}
      repeat with t in tabs of w
        try
          if URL of t starts with "http://localhost:$PORT" then
            set end of closingTabs to t
          end if
        end try
      end repeat
      repeat with t in closingTabs
        close t
      end repeat
    end repeat
    try
      set URL of current tab of front window to "http://localhost:$PORT"
    on error
      make new document with properties {URL:"http://localhost:$PORT"}
    end try
  end tell
on error
  do shell script "open -a Safari http://localhost:$PORT"
end try
OSA
  sleep 1
  open -a Safari "http://localhost:$PORT" >/dev/null 2>&1 || open "http://localhost:$PORT" >/dev/null 2>&1 || true
}
        cd "$PROJECT_ROOT" || exit 1
        REBUILD_LOG="$STATE_DIR/rebuild_and_open.log"
        DB_PATH="$STATE_DIR/sales_system.db"

        echo "[$(date '+%Y-%m-%d %H:%M:%S')] 开始执行重建" > "$REBUILD_LOG"
        stop_service

        pids=$(lsof -t "$DB_PATH" 2>/dev/null | tr '
' ' ' || true)
        if [ -n "$pids" ]; then
          for pid in $pids; do kill "$pid" >/dev/null 2>&1 || true; done
          sleep 1
        fi

        set +e
        REBUILD_OUTPUT=$($PYTHON_BIN "$RUN_DAILY" --mode rebuild 2>&1)
        REBUILD_STATUS=$?
        set -e
        printf '%s\n' "$REBUILD_OUTPUT" >> "$REBUILD_LOG"
        if [ $REBUILD_STATUS -ne 0 ]; then
          echo "$REBUILD_OUTPUT"
          exit $REBUILD_STATUS
        fi

        start_service
        if wait_for_http 20; then
          MESSAGE="历史数据已重建，已确认 http://localhost:$PORT 可访问"
          echo "$MESSAGE" | tee -a "$REBUILD_LOG"
          ( open_browser >/dev/null 2>&1 || true ) &!
          exit 0
        fi
        cat "$LOG_FILE"
        exit 1
