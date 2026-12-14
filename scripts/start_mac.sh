#!/usr/bin/env bash
# InfiniteBuild on a Mac (Apple silicon or Intel): installs what's missing, creates one
# emulator image, saves the fast-boot snapshot, starts N devices, opens the dashboard.
#   ./scripts/start_mac.sh          # 4 phones
#   ./scripts/start_mac.sh 2 tablet # 2 tablets
set -euo pipefail
N="${1:-4}"
PROFILE="${2:-phone}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
SDK="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
ARCH="$( [ "$(uname -m)" = "arm64" ] && echo arm64-v8a || echo x86_64 )"
IMAGE="system-images;android-34;google_apis;$ARCH"   # Google APIs = Play services + root
VENV="$HOME/.infinitebuild-venv"

say() { printf "\n\033[1;35m==> %s\033[0m\n" "$*"; }

say "1/6 Python environment"
# InfiniteBuild needs Python 3.10+. macOS ships 3.9, so find a newer one or install it.
PY=""
for c in python3.13 python3.12 python3.11 python3.10 \
         /opt/homebrew/bin/python3 /usr/local/bin/python3 \
         /Library/Frameworks/Python.framework/Versions/Current/bin/python3 python3; do
  p="$(command -v "$c" 2>/dev/null || true)"
  [ -n "$p" ] && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null && PY="$p" && break
done
if [ -z "$PY" ]; then
  if command -v brew >/dev/null; then
    echo "Python 3.10+ not found; installing Python 3.12 with Homebrew..."
    brew install python@3.12
    PY="$(brew --prefix)/bin/python3.12"
  else
    echo "Python 3.10+ not found; installing it with uv (no admin needed)..."
    command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
    UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
    "$UV" python install 3.12
    PY="$("$UV" python find 3.12)"
  fi
fi
echo "using $("$PY" --version) at $PY"
# a venv made earlier with an old Python is replaced
if [ -x "$VENV/bin/python" ] && ! "$VENV/bin/python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "replacing old Python 3.9 environment"; mv "$VENV" "$VENV.old-$(date +%s)"
fi
[ -d "$VENV" ] || "$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
if [ -n "${INFINITEBUILD_RELEASE_INSTALL:-}" ]; then
  "$VENV/bin/pip" install -q "$HERE[mac]"      # a release: the app can update itself
else
  "$VENV/bin/pip" install -q -e "$HERE[mac]"   # a source folder: your edits take effect directly
fi
"$VENV/bin/python" -m playwright install chromium >/dev/null
# mitmproxy (API capture) gets its own environment: its pinned libraries clash with mcp's
[ -x "$HOME/.infinitebuild-mitm/bin/mitmdump" ] || { "$PY" -m venv "$HOME/.infinitebuild-mitm" && \
  "$HOME/.infinitebuild-mitm/bin/pip" install -q --upgrade pip && "$HOME/.infinitebuild-mitm/bin/pip" install -q mitmproxy; }
DF="$VENV/bin/infinitebuild"

# iOS simulators (optional): need Xcode; idb adds taps, typing and live video
if [ -d "/Applications/Xcode.app" ]; then
  command -v idb_companion >/dev/null || { command -v brew >/dev/null && brew install facebook/fb/idb-companion || true; }
  [ -x "$HOME/.infinitebuild-idb/bin/idb" ] || { "$PY" -m venv "$HOME/.infinitebuild-idb" && "$HOME/.infinitebuild-idb/bin/pip" install -q --upgrade pip && "$HOME/.infinitebuild-idb/bin/pip" install -q fb-idb || true; }
  echo "iOS simulators: ready (Xcode found)"
else
  echo "iOS simulators: install Xcode from the Mac App Store to enable them (optional)"
fi

say "2/6 Android SDK tools"
SDKMANAGER=""
for c in "$SDK/cmdline-tools/latest/bin/sdkmanager" "$(command -v sdkmanager || true)"; do
  [ -n "$c" ] && [ -x "$c" ] && SDKMANAGER="$c" && break
done
if [ -z "$SDKMANAGER" ]; then
  if command -v brew >/dev/null; then
    echo "Installing Android command-line tools with Homebrew..."
    brew install --cask android-commandlinetools
    SDKMANAGER="$(command -v sdkmanager)"
    SDK="$(brew --prefix)/share/android-commandlinetools"
  else
    echo "Android command-line tools not found."
    echo "Open Android Studio > Settings > Languages & Frameworks > Android SDK > SDK Tools,"
    echo "tick 'Android SDK Command-line Tools (latest)', Apply, then run this script again."
    exit 1
  fi
fi
# Android's SDK tools need Java 17+. Use an installed JDK, Android Studio's bundled one, or install it.
if ! /usr/libexec/java_home -v 17+ >/dev/null 2>&1; then
  if [ -d "/Applications/Android Studio.app/Contents/jbr/Contents/Home" ]; then
    export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
  elif command -v brew >/dev/null; then
    [ -d "$(brew --prefix)/opt/openjdk@17" ] || { echo "Installing Java 17 with Homebrew..."; brew install openjdk@17; }
    export JAVA_HOME="$(brew --prefix)/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home"
  else
    echo "Java 17+ is required: install it from https://adoptium.net and run this script again."; exit 1
  fi
else
  export JAVA_HOME="$(/usr/libexec/java_home -v 17+)"
fi
export PATH="$JAVA_HOME/bin:$PATH"
echo "using Java at $JAVA_HOME"
export ANDROID_HOME="$SDK" ANDROID_SDK_ROOT="$SDK"
AVDMANAGER="$(dirname "$SDKMANAGER")/avdmanager"
yes | "$SDKMANAGER" --sdk_root="$SDK" --licenses >/dev/null 2>&1 || true
echo "Downloading Android emulator + system image (~1.5 GB). Progress bar below; this can take 5-15 minutes."
# `yes |` answers any license question automatically, and the progress bar stays visible
yes | "$SDKMANAGER" --sdk_root="$SDK" "cmdline-tools;latest" "platform-tools" "emulator" "$IMAGE" || true
# use the Android tools that now live INSIDE the SDK, so every tool agrees on where the SDK is
if [ -x "$SDK/cmdline-tools/latest/bin/sdkmanager" ]; then
  SDKMANAGER="$SDK/cmdline-tools/latest/bin/sdkmanager"
  AVDMANAGER="$SDK/cmdline-tools/latest/bin/avdmanager"
fi
IMG_DIR="$SDK/system-images/android-34/google_apis/$ARCH"
[ -f "$IMG_DIR/system.img" ] || { echo "The Android system image did not download to $IMG_DIR (see messages above)."; exit 1; }
[ -x "$SDK/emulator/emulator" ] && [ -x "$SDK/platform-tools/adb" ] || { echo "Android SDK packages did not install (see messages above)."; exit 1; }
export PATH="$SDK/platform-tools:$SDK/emulator:$PATH"
export INFINITEBUILD_ADB="$SDK/platform-tools/adb" INFINITEBUILD_BACKEND=avd

say "3/6 Emulator image 'fleet'"
if ! "$SDK/emulator/emulator" -list-avds | grep -qx fleet; then
  echo no | "$AVDMANAGER" create avd -n fleet -k "$IMAGE" -d pixel_7 --force
fi

say "4/6 Fast-boot snapshot (first time only, ~2-4 min)"
SNAP="$HOME/.android/avd/fleet.avd/snapshots/fleet-ready"
if [ ! -d "$SNAP" ]; then
  "$DF" prepare --avd fleet
else
  echo "snapshot already saved"
fi

say "5/6 Starting $N x $PROFILE"
RUNNING="$("$SDK/platform-tools/adb" devices | grep -c '^emulator-.*device$' || true)"
if [ "$RUNNING" -ge "$N" ]; then
  echo "$RUNNING emulators already running"
else
  "$DF" up "$PROFILE:$((N - RUNNING))" --backend avd
fi
"$DF" status

say "6/6 InfiniteBuild app"
# remember paths + your device set so the app (opened from the Dock, no Terminal) has them
"$VENV/bin/python" - "$SDK" "$JAVA_HOME" "$PROFILE:$N" <<'PY'
import json, os, sys
from pathlib import Path
sdk, java, mix = sys.argv[1:4]
home = Path.home() / ".infinitebuild"; home.mkdir(exist_ok=True)
(home / "env.json").write_text(json.dumps({
    "ANDROID_HOME": sdk, "ANDROID_SDK_ROOT": sdk, "JAVA_HOME": java,
    "INFINITEBUILD_ADB": f"{sdk}/platform-tools/adb", "INFINITEBUILD_BACKEND": "avd",
    "PATH_PREPEND": [f"{java}/bin", f"{sdk}/platform-tools", f"{sdk}/emulator"]}, indent=1))
cfg_file = home / "config.json"
cfg = json.loads(cfg_file.read_text()) if cfg_file.exists() else {}
cfg.setdefault("autostart", mix)
cfg_file.write_text(json.dumps(cfg, indent=2))
PY
bash "$HERE/scripts/build_mac_app.sh"
pkill -f "infinitebuild dashboard" 2>/dev/null || true   # the app runs its own dashboard
pkill -f "[i]nfinitebuild.macapp" 2>/dev/null || true
pkill -f "[d]roidfleet.macapp" 2>/dev/null || true   # the app's old name
pkill -f "[d]roidfleet dashboard" 2>/dev/null || true
rm -rf "$HOME/Applications/DroidFleet.app"            # replaced by InfiniteBuild.app
open "$HOME/Applications/InfiniteBuild.app"
echo
echo "InfiniteBuild is now an app: ~/Applications/InfiniteBuild.app (also in Launchpad)."
echo "Next time just open it from the Dock or Launchpad; no Terminal needed."
echo "Tip: right-click its Dock icon > Options > Keep in Dock."
[ -n "${INFINITEBUILD_RELEASE_INSTALL:-}" ] || echo "Connect Claude Code (run inside your app folder; see SECURITY.md):  $DF connect-claude"
