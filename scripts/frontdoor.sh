#!/usr/bin/env bash
# The `infinitebuild` command that Homebrew installs. It is a front door:
#   infinitebuild setup   downloads the newest verified release (checksum + build provenance) and
#                         sets up Java, the Android SDK, emulators and the menu-bar app
#   infinitebuild <cmd>   runs the managed app in ~/.infinitebuild-venv, which updates itself
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="${INFINITEBUILD_VENV:-$HOME/.infinitebuild-venv}"
EXE="$VENV/bin/infinitebuild"
case "${1:-}" in
  setup)
    shift
    while [ $# -gt 0 ]; do
      case "$1" in
        --devices) export INFINITEBUILD_DEVICES="${2:?--devices needs a number}"; shift 2 ;;
        --devices=*) export INFINITEBUILD_DEVICES="${1#*=}"; shift ;;
        *) echo "unknown option: $1"; exit 2 ;;
      esac
    done
    # Homebrew puts install.sh next to this file; in the source tree it is one folder up
    for i in "$HERE/install.sh" "$HERE/../install.sh"; do [ -f "$i" ] && exec bash "$i"; done
    echo "install.sh is missing next to $0"; exit 1 ;;
  where)
    echo "this command: Homebrew front door ($HERE)"
    if [ -x "$EXE" ]; then echo "managed app:  $EXE"; else echo "managed app:  not set up yet — run: infinitebuild setup"; fi
    exit 0 ;;
esac
if [ -x "$EXE" ]; then exec "$EXE" "$@"; fi
echo "InfiniteBuild isn't set up yet. Run:  infinitebuild setup"
exit 1
