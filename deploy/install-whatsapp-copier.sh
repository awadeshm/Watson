#!/bin/zsh
# Install "Watson WhatsApp Copier" (deploy/whatsapp-copier/main.swift) and its
# launchd agent com.watson.whatsapp-copier (hourly).
#
# It's the only program that needs Full Disk Access (to read WhatsApp's database);
# Watson itself reads the snapshot in data/whatsapp/. macOS ties that permission
# to this exact build (ad-hoc signed), so the app is built ONCE and kept: running
# this script again only reloads the agent. Rebuild (and re-tick it in Full Disk
# Access) only after changing main.swift: deploy/install-whatsapp-copier.sh --rebuild
set -euo pipefail
ROOT=${0:A:h:h}
APP="$ROOT/Watson WhatsApp Copier.app"
EXE="$APP/Contents/MacOS/watson-whatsapp-copier"
LABEL=com.watson.whatsapp-copier

if [[ ! -x $EXE || ${1:-} == --rebuild ]]; then
  rm -rf "$APP"
  mkdir -p "$APP/Contents/MacOS" "$ROOT/data/logs"
  cat > "$APP/Contents/Info.plist" <<INFO
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>com.watson.whatsapp-copier</string>
  <key>CFBundleName</key><string>Watson WhatsApp Copier</string>
  <key>CFBundleDisplayName</key><string>Watson WhatsApp Copier</string>
  <key>CFBundleExecutable</key><string>watson-whatsapp-copier</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSUIElement</key><true/>
  <key>LSBackgroundOnly</key><true/>
</dict>
</plist>
INFO
  xcrun swiftc -O -o "$EXE" "$ROOT/deploy/whatsapp-copier/main.swift" -lsqlite3
  codesign --force --sign - --identifier com.watson.whatsapp-copier "$APP"
  echo "Built $APP: add it in System Settings → Privacy & Security → Full Disk Access"
fi

plist=~/Library/LaunchAgents/$LABEL.plist
cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>AssociatedBundleIdentifiers</key><array><string>com.watson.whatsapp-copier</string></array>
  <key>ProgramArguments</key><array><string>$EXE</string></array>
  <key>RunAtLoad</key><true/>
  <key>StartInterval</key><integer>3600</integer>
  <key>StandardOutPath</key><string>$ROOT/data/logs/whatsapp-copier.log</string>
  <key>StandardErrorPath</key><string>$ROOT/data/logs/whatsapp-copier.log</string>
</dict>
</plist>
PLIST
launchctl bootout gui/$(id -u)/$LABEL 2>/dev/null || true
launchctl bootstrap gui/$(id -u) "$plist"
echo "Loaded $LABEL (hourly)"
