#!/usr/bin/env bash
# InfiniteBuild installer. Paste into Terminal:
#   curl -fsSL https://raw.githubusercontent.com/achiliesvvi-oss/infinitebuild/main/install.sh | bash
# Downloads the latest release to ~/InfiniteBuild, installs what's missing (Python, Java,
# Android tools), creates the emulators and puts InfiniteBuild.app in ~/Applications.
# Running it again updates InfiniteBuild and skips everything already installed.
set -euo pipefail
REPO="${INFINITEBUILD_REPO:-achiliesvvi-oss/infinitebuild}"
API="${INFINITEBUILD_GITHUB_API:-https://api.github.com}"
ROOT="${INFINITEBUILD_INSTALL_ROOT:-$HOME/InfiniteBuild}"
DEVICES="${INFINITEBUILD_DEVICES:-4}"
TTY="${INFINITEBUILD_TTY:-/dev/tty}"   # answers come from the keyboard even under curl | bash

say() { printf "\n\033[1;35m==> %s\033[0m\n" "$*"; }
case "${INFINITEBUILD_OS:-$(uname -s)}" in
  Darwin) ;;
  Linux)  echo "On Linux servers use scripts/setup_linux.sh from the repository (redroid backend)."; exit 1 ;;
  *)      echo "InfiniteBuild runs on macOS and Linux."; exit 1 ;;
esac

say "Finding the latest InfiniteBuild"
JSON="$(curl -fsSL -H 'Accept: application/vnd.github+json' "$API/repos/$REPO/releases/latest" 2>/dev/null || true)"
TAG="$(printf '%s' "$JSON" | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -1)"
if [ -n "$TAG" ]; then
  VERSION="${TAG#v}"; URL="$API/repos/$REPO/tarball/$TAG"
else
  VERSION="main"; URL="https://codeload.github.com/$REPO/tar.gz/refs/heads/main"
  echo "no release published yet; installing the main branch"
fi
DEST="$ROOT/versions/$VERSION"
if [ "$VERSION" = "main" ] || [ ! -f "$DEST/pyproject.toml" ]; then
  echo "downloading $VERSION"
  TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
  curl -fsSL "$URL" -o "$TMP/src.tgz"
  mkdir -p "$TMP/x" && tar -xzf "$TMP/src.tgz" -C "$TMP/x"
  rm -rf "$DEST.new" && mkdir -p "$ROOT/versions" && mv "$TMP/x"/* "$DEST.new"
  rm -rf "$DEST.old"; [ -d "$DEST" ] && mv "$DEST" "$DEST.old"; mv "$DEST.new" "$DEST"; rm -rf "$DEST.old"
fi
ln -sfn "$DEST" "$ROOT/current"
chmod +x "$DEST"/scripts/*.sh 2>/dev/null || true
echo "InfiniteBuild $VERSION is in $ROOT"

# the rest (Python, Java, Android SDK, emulators, the app) is the same script developers use
INFINITEBUILD_RELEASE_INSTALL=1 bash "$DEST/scripts/start_mac.sh" "$DEVICES" phone <"$TTY"

if command -v claude >/dev/null 2>&1; then
  printf "\nConnect InfiniteBuild to Claude Code and let Claude use its tools without asking each time? [Y/n] "
  read -r ans <"$TTY" || ans=""
  case "$ans" in n|N|no|No) echo "Skipped. Later: infinitebuild connect-claude";;
    *) "${INFINITEBUILD_VENV:-$HOME/.infinitebuild-venv}/bin/infinitebuild" connect-claude ;; esac
fi
