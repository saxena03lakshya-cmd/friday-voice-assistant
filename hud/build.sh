#!/usr/bin/env bash
# Build hud/FridayHUD.app (native overlay) and export the FRIDAY icon.
set -e
cd "$(dirname "$0")"
APP=FridayHUD.app
rm -rf "$APP" && mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
swiftc -O -o "$APP/Contents/MacOS/FridayHUD" FridayHUD.swift -framework Cocoa -framework WebKit -framework Network
cp index.html "$APP/Contents/Resources/index.html"
cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>com.friday.hud</string>
  <key>CFBundleName</key><string>FridayHUD</string>
  <key>CFBundleExecutable</key><string>FridayHUD</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
EOF
codesign --force -s - "$APP" >/dev/null 2>&1
mkdir -p screens
for s in listening thinking speaking; do "$APP/Contents/MacOS/FridayHUD" --screenshot "$s" "screens/$s.png"; done
"$APP/Contents/MacOS/FridayHUD" --export-icon friday_icon.png
# .icns for Friday.app
rm -rf Friday.iconset && mkdir Friday.iconset
for sz in 16 32 128 256 512; do
  sips -z $sz $sz friday_icon.png --out Friday.iconset/icon_${sz}x${sz}.png >/dev/null
  sips -z $((sz*2)) $((sz*2)) friday_icon.png --out Friday.iconset/icon_${sz}x${sz}@2x.png >/dev/null
done
iconutil -c icns Friday.iconset -o Friday.icns && rm -rf Friday.iconset
du -sh "$APP"
