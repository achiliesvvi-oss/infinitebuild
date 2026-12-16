#!/bin/bash
# Builds dist/InfiniteBuild-<version>.dmg: a small app that sets InfiniteBuild up on first open and
# starts it after that. Runs on macOS (GitHub's macos runners). Signing and notarization happen
# only when these are set (otherwise the build is unsigned and the release doesn't attach it):
#   MAC_CERT_P12_BASE64, MAC_CERT_PASSWORD   "Developer ID Application" certificate, exported as .p12
#   MAC_NOTARY_KEY_BASE64, MAC_NOTARY_KEY_ID, MAC_NOTARY_ISSUER   App Store Connect API key (.p8)
set -euo pipefail
HERE="$(cd "$(dirname "$0")/../.." && pwd)"
VER="${1:?usage: build_dmg.sh <version>}"
[[ "$VER" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "not a version: $VER"; exit 1; }
OUT="$HERE/dist"; WORK="$(mktemp -d)"; APP="$WORK/InfiniteBuild.app"
trap 'rm -rf "$WORK"; [ -n "${KC:-}" ] && security delete-keychain "$KC" 2>/dev/null || true' EXIT
mkdir -p "$OUT" "$APP/Contents/MacOS" "$APP/Contents/Resources"

echo "--- compiling the launcher"
# the launcher: one universal binary (Apple silicon + Intel)
clang -O2 -Wall -Wextra -Werror -arch arm64 -arch x86_64 -mmacosx-version-min=11.0 \
  -o "$APP/Contents/MacOS/InfiniteBuild" "$HERE/scripts/mac/launcher.c"
install -m 755 "$HERE/scripts/mac/launch.sh" "$HERE/install.sh" "$APP/Contents/Resources/"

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
  <key>CFBundleShortVersionString</key><string>$VER</string>
  <key>CFBundleVersion</key><string>$VER</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LSApplicationCategoryType</key><string>public.app-category.developer-tools</string>
</dict></plist>
PLIST

echo "--- drawing the icon"
ICONS="$WORK/icons"; python3 -m venv "$WORK/py" && "$WORK/py/bin/pip" install -q pillow
PYTHONPATH="$HERE" "$WORK/py/bin/python" -m infinitebuild.appicon "$ICONS" >/dev/null
iconutil -c icns "$ICONS/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns"

SIGNED=0
if [ -n "${MAC_CERT_P12_BASE64:-}" ]; then
  KC="$WORK/build.keychain"; KCPW="$(uuidgen)"
  security create-keychain -p "$KCPW" "$KC"
  security set-keychain-settings -lut 900 "$KC"
  security unlock-keychain -p "$KCPW" "$KC"
  printf '%s' "$MAC_CERT_P12_BASE64" | base64 --decode > "$WORK/cert.p12"
  security import "$WORK/cert.p12" -k "$KC" -P "$MAC_CERT_PASSWORD" -T /usr/bin/codesign >/dev/null
  rm -f "$WORK/cert.p12"
  security set-key-partition-list -S apple-tool:,apple: -s -k "$KCPW" "$KC" >/dev/null
  security list-keychains -d user -s "$KC" $(security list-keychains -d user | tr -d '"')
  IDENTITY="$(security find-identity -v -p codesigning "$KC" | sed -n 's/.*"\(Developer ID Application:.*\)"/\1/p' | head -1)"
  [ -n "$IDENTITY" ] || { echo "no Developer ID Application identity in the certificate"; exit 1; }
  codesign --force --options runtime --timestamp --sign "$IDENTITY" "$APP"
  codesign --verify --strict --deep --verbose=2 "$APP"
  SIGNED=1
fi

DMG="$OUT/InfiniteBuild-$VER.dmg"
rm -f "$DMG"
STAGE="$WORK/dmg"; mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"                 # the disk image holds the app and a link to drag it onto
ln -s /Applications "$STAGE/Applications"
echo "--- making the disk image"
# GitHub's macOS runners sometimes stall hdiutil while XProtect scans the new image: retry, and
# stop XProtect's scan between tries (CI only)
tmo() {  # macOS has no `timeout`; perl's alarm does the same
  if command -v gtimeout >/dev/null; then gtimeout "$@"; else perl -e 'alarm shift; exec @ARGV' "$@"; fi; }
for try in 1 2 3; do
  if tmo 300 hdiutil create -quiet -volname "InfiniteBuild" -fs HFS+ -format UDZO \
       -srcfolder "$STAGE" "$DMG"; then break; fi
  rm -f "$DMG"; [ "$try" = 3 ] && { echo "hdiutil failed"; exit 1; }
  [ -n "${CI:-}" ] && sudo pkill -9 XProtect 2>/dev/null || true
  sleep 5
done

if [ "$SIGNED" = 1 ]; then
  codesign --force --timestamp --sign "$IDENTITY" "$DMG"
  if [ -n "${MAC_NOTARY_KEY_BASE64:-}" ]; then
    printf '%s' "$MAC_NOTARY_KEY_BASE64" | base64 --decode > "$WORK/notary.p8"
    xcrun notarytool submit "$DMG" --key "$WORK/notary.p8" --key-id "$MAC_NOTARY_KEY_ID" \
      --issuer "$MAC_NOTARY_ISSUER" --wait --timeout 30m
    rm -f "$WORK/notary.p8"
    xcrun stapler staple "$DMG"
    spctl --assess --type open --context context:primary-signature --verbose "$DMG"
    echo "signed=notarized" >> "${GITHUB_OUTPUT:-/dev/null}"
  else
    echo "signed=signed" >> "${GITHUB_OUTPUT:-/dev/null}"
  fi
else
  echo "⚠ unsigned build (no MAC_CERT_P12_BASE64): fine for testing, not attached to releases"
  echo "signed=no" >> "${GITHUB_OUTPUT:-/dev/null}"
fi
echo "built $DMG"
