#!/bin/bash
# Builds ~/Applications/InfiniteBuild.app (Dock icon, own window, menu-bar icon).
# The app runs InfiniteBuild from ~/.infinitebuild-venv, so run scripts/start_mac.sh once first.
set -euo pipefail
# The signed InfiniteBuild.app from the .dmg already launches the same thing: don't make a second app
SIGNED="${INFINITEBUILD_SIGNED_APP:-/Applications/InfiniteBuild.app}"
if [ -n "${INFINITEBUILD_SKIP_APP_BUILD:-}" ] || [ -f "$SIGNED/Contents/Resources/launch.sh" ]; then
  echo "Using the signed InfiniteBuild app; not building another one"; exit 0
fi
HERE="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$HOME/.infinitebuild-venv"
APP="$HOME/Applications/InfiniteBuild.app"
[ -x "$VENV/bin/python" ] || { echo "Run scripts/start_mac.sh first (it creates $VENV)."; exit 1; }

"$VENV/bin/pip" install -q -e "$HERE[mac]"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
VERSION="$("$VENV/bin/python" -c 'import infinitebuild; print(infinitebuild.__version__)')"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>InfiniteBuild</string>
  <key>CFBundleDisplayName</key><string>InfiniteBuild</string>
  <key>CFBundleIdentifier</key><string>dev.infinitebuild.app</string>
  <key>CFBundleExecutable</key><string>InfiniteBuild</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LSApplicationCategoryType</key><string>public.app-category.developer-tools</string>
</dict></plist>
PLIST

cat > "$APP/Contents/MacOS/InfiniteBuild" <<LAUNCH
#!/bin/bash
mkdir -p "\$HOME/.infinitebuild"
cd "\$HOME/.infinitebuild"   # screenshots/, runs/ etc. go here when started from the app
exec "$VENV/bin/python" -m infinitebuild.macapp >> "\$HOME/.infinitebuild/app.log" 2>&1
LAUNCH
chmod +x "$APP/Contents/MacOS/InfiniteBuild"

ICONTMP="$(mktemp -d)"
"$VENV/bin/python" -m infinitebuild.appicon "$ICONTMP" >/dev/null
if command -v iconutil >/dev/null; then
  iconutil -c icns "$ICONTMP/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns"
else
  cp "$ICONTMP/icon_1024.png" "$APP/Contents/Resources/AppIcon.png"
fi
rm -rf "$ICONTMP"
touch "$APP"   # make Finder pick up the new icon
echo "Built $APP"
