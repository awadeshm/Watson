#!/bin/zsh
# Install / reload Watson's launchd agents: com.watson.service and
# com.watson.cloudflared (the Cloudflare Tunnel, once data/cloudflared/config.yml exists).
#
# launchd runs Watson.app/Contents/MacOS/Watson (a launcher inside a minimal
# app bundle, id com.watson) so macOS lists it as "Watson" in Login Items &
# Extensions > App Background Activity, not "Python".
# It's a LaunchAgent (not a daemon) so `claude -p` can reach the login
# keychain; this Mac auto-logs in, so it starts at boot.
set -euo pipefail
ROOT=${0:A:h:h}
APP=$ROOT/Watson.app

# -- Watson.app --------------------------------------------------------------
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$ROOT/data/logs"
cat > "$APP/Contents/Info.plist" <<INFO
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>com.watson</string>
  <key>CFBundleName</key><string>Watson</string>
  <key>CFBundleDisplayName</key><string>Watson</string>
  <key>CFBundleExecutable</key><string>Watson</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSUIElement</key><true/>
  <key>LSBackgroundOnly</key><true/>
</dict>
</plist>
INFO
cat > "$APP/Contents/MacOS/Watson" <<LAUNCHER
#!/bin/zsh
# Watson launcher. 'service' runs the Watson service; 'tunnel' runs cloudflared.
cd "$ROOT"
case "\${1:-service}" in
  service) exec "$ROOT/.venv/bin/python" -m watson.service ;;
  tunnel)  exec /opt/homebrew/bin/cloudflared tunnel --no-autoupdate --config "$ROOT/data/cloudflared/config.yml" run ;;
  *) echo "usage: Watson service|tunnel" >&2; exit 64 ;;
esac
LAUNCHER
chmod +x "$APP/Contents/MacOS/Watson"
codesign --force --sign - "$APP" >/dev/null
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP"

# -- launchd agents ----------------------------------------------------------
# install_agent LABEL MODE LOGNAME
install_agent() {
  local label=$1 mode=$2 logname=$3 plist=~/Library/LaunchAgents/$1.plist
  cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>AssociatedBundleIdentifiers</key><array><string>com.watson</string></array>
  <key>ProgramArguments</key>
  <array><string>$APP/Contents/MacOS/Watson</string><string>$mode</string></array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>StandardOutPath</key><string>$ROOT/data/logs/$logname.out.log</string>
  <key>StandardErrorPath</key><string>$ROOT/data/logs/$logname.err.log</string>
</dict>
</plist>
PLIST
  launchctl bootout gui/$(id -u)/$label 2>/dev/null || true
  for i in {1..30}; do launchctl print gui/$(id -u)/$label >/dev/null 2>&1 || break; sleep 1; done
  launchctl bootstrap gui/$(id -u) "$plist"
  echo "Loaded $label ($mode)"
}

install_agent com.watson.service service service
# The tunnel agent is installed once the tunnel exists (deploy step 4).
if [[ -f $ROOT/data/cloudflared/config.yml ]]; then
  install_agent com.watson.cloudflared tunnel cloudflared
fi
