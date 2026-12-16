#!/usr/bin/env bash
# InfiniteBuild installer. Read it first, then run it:
#   curl -fsSLO https://raw.githubusercontent.com/achiliesvvi-oss/infinitebuild/main/install.sh
#   less install.sh && bash install.sh
# Pin a version with INFINITEBUILD_VERSION=0.7.0 (and a hash you reviewed with INFINITEBUILD_SHA256=...).
# The download must match the release's published SHA256; with the GitHub CLI installed its build
# provenance is checked too. Nothing is pre-approved in Claude Code.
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

say "Finding InfiniteBuild ${INFINITEBUILD_VERSION:-(latest release)}"
# A private repository answers anonymous requests with "not found": then use your signed-in GitHub CLI.
GHX="${INFINITEBUILD_GH-$(command -v gh || true)}"
api() { curl -fsSL -H 'Accept: application/vnd.github+json' "$API/$1" 2>/dev/null ||
        { [ -n "$GHX" ] && "$GHX" api "$1" 2>/dev/null; }; }
fetch() {  # fetch <asset name> <file>: public download, or through gh for a private repository
  curl -fsSL "$(asset "$1")" -o "$2" 2>/dev/null ||
    { [ -n "$GHX" ] && "$GHX" release download "$TAG" --repo "$REPO" --pattern "$1" --output "$2" --clobber; }; }
if [ -n "${INFINITEBUILD_VERSION:-}" ]; then
  JSON="$(api "repos/$REPO/releases/tags/v${INFINITEBUILD_VERSION#v}")"
else
  JSON="$(api "repos/$REPO/releases/latest")"
fi
TAG="$(printf '%s' "$JSON" | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -1)"
[ -n "$TAG" ] || { echo "couldn't find a published release"; exit 1; }
VERSION="${TAG#v}"
asset() { printf '%s' "$JSON" | tr ',' '\n' | sed -n "s/.*\"browser_download_url\": *\"\([^\"]*\/$1\)\".*/\1/p" | head -1; }
URL="$(asset "infinitebuild-$VERSION.tar.gz")"; SUMS="$(asset SHA256SUMS)"
DEST="$ROOT/versions/$VERSION"
if [ ! -f "$DEST/pyproject.toml" ]; then
  echo "downloading $VERSION"
  TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
  if [ -z "$URL" ] || [ -z "$SUMS" ]; then
    [ "${INFINITEBUILD_ALLOW_UNVERIFIED:-}" = 1 ] || { echo "release $VERSION has no verified download yet; not installing"; exit 1; }
    URL="$API/repos/$REPO/tarball/$TAG"; echo "⚠️ installing $VERSION WITHOUT verification"
  fi
  if [ -n "$SUMS" ]; then fetch "infinitebuild-$VERSION.tar.gz" "$TMP/src.tgz"; else curl -fsSL "$URL" -o "$TMP/src.tgz"; fi
  if [ -n "$SUMS" ]; then
    fetch SHA256SUMS "$TMP/SHA256SUMS"
    WANT="${INFINITEBUILD_SHA256:-$(awk -v f="infinitebuild-$VERSION.tar.gz" '$2==f || $2=="*"f {print $1}' "$TMP/SHA256SUMS")}"
    GOT="$( (shasum -a 256 "$TMP/src.tgz" 2>/dev/null || sha256sum "$TMP/src.tgz") | awk '{print $1}')"
    [ -n "$WANT" ] && [ "$GOT" = "$WANT" ] || { echo "❌ checksum mismatch ($GOT); not installing"; exit 1; }
    echo "✓ checksum $GOT"
    GH="${INFINITEBUILD_GH-$(command -v gh || true)}"
    if [ -n "$GH" ]; then
      if "$GH" attestation verify "$TMP/src.tgz" --repo "$REPO" --signer-workflow "$REPO/.github/workflows/release.yml" >/dev/null 2>&1; then
        echo "✓ built by $REPO's release workflow (provenance verified)"
      elif [ "${INFINITEBUILD_ALLOW_UNSIGNED:-}" = "1" ]; then echo "⚠ provenance not verified; installing because INFINITEBUILD_ALLOW_UNSIGNED=1"
      else echo "❌ build provenance couldn't be verified (gh attestation verify); not installing."
           echo "   If you trust this release anyway, rerun with INFINITEBUILD_ALLOW_UNSIGNED=1"; exit 1; fi
    fi
  fi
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
  printf "\nAdd InfiniteBuild to Claude Code? Claude will ask before using its tools; nothing is pre-approved. [Y/n] "
  read -r ans <"$TTY" || ans=""
  case "$ans" in n|N|no|No) echo "Skipped. Later: infinitebuild connect-claude";;
    *) "${INFINITEBUILD_VENV:-$HOME/.infinitebuild-venv}/bin/infinitebuild" connect-claude --approve none ;; esac
  echo "In a project, to let Claude drive emulators without asking each time: infinitebuild connect-claude (see SECURITY.md)"
fi
if command -v codex >/dev/null 2>&1; then
  printf "\nAdd InfiniteBuild to OpenAI Codex too? [Y/n] "
  read -r ans <"$TTY" || ans=""
  case "$ans" in n|N|no|No) echo "Skipped. Later: infinitebuild connect-codex";;
    *) "${INFINITEBUILD_VENV:-$HOME/.infinitebuild-venv}/bin/infinitebuild" connect-codex ;; esac
fi
