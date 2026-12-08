#!/usr/bin/env bash
# Build hud/FridayKey.app (F5 toggle helper) and (re)install its LaunchAgent com.friday.key.
set -e
cd "$(dirname "$0")"
PROJECT="$(cd .. && pwd)"
APP=FridayKey.app
rm -rf "$APP" && mkdir -p "$APP/Contents/MacOS"
swiftc -O -o "$APP/Contents/MacOS/FridayKey" FridayKey.swift -framework Cocoa -framework Carbon
cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>com.friday.key</string>
  <key>CFBundleName</key><string>FridayKey</string>
  <key>CFBundleExecutable</key><string>FridayKey</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSUIElement</key><true/>
</dict></plist>
EOF
codesign --force -s - "$APP" >/dev/null 2>&1

PLIST="$HOME/Library/LaunchAgents/com.friday.key.plist"
mkdir -p "$HOME/Library/LaunchAgents" "$PROJECT/logs"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.friday.key</string>
  <key>ProgramArguments</key><array>
    <string>$PROJECT/hud/$APP/Contents/MacOS/FridayKey</string>
    <string>$PROJECT</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardErrorPath</key><string>$PROJECT/logs/fridaykey.log</string>
</dict></plist>
EOF
launchctl bootout "gui/$(id -u)/com.friday.key" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
du -sh "$APP"
