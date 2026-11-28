#!/bin/zsh
# Install / reload the Watson service as a launchd agent (com.watson.service).
# It's a LaunchAgent (not a daemon) so `claude -p` can reach the login
# keychain; this Mac auto-logs in, so it starts at boot.
set -euo pipefail
ROOT=${0:A:h:h}
LABEL=com.watson.service
PLIST=~/Library/LaunchAgents/$LABEL.plist
mkdir -p "$ROOT/data/logs"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>$ROOT/.venv/bin/python</string><string>-m</string><string>watson.service</string></array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>StandardOutPath</key><string>$ROOT/data/logs/service.out.log</string>
  <key>StandardErrorPath</key><string>$ROOT/data/logs/service.err.log</string>
</dict>
</plist>
PLIST
launchctl bootout gui/$(id -u)/$LABEL 2>/dev/null || true
launchctl bootstrap gui/$(id -u) "$PLIST"
echo "Loaded $LABEL"
