#!/usr/bin/env bash
# Once, before publishing: point the installer, updater, README and Claude plugin at your GitHub repo.
#   bash scripts/set_repo.sh jaysantana/infinitebuild
set -euo pipefail
cd "$(dirname "$0")/.."
R="${1:?usage: set_repo.sh <github-user>/<repo>}"
[[ "$R" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { echo "expected <github-user>/<repo>"; exit 1; }
grep -rlI 'YOUR-GITHUB-USER/infinitebuild' --exclude-dir=.git --exclude=set_repo.sh . | while read -r f; do
  sed -i.bak "s#YOUR-GITHUB-USER/infinitebuild#$R#g" "$f" && rm "$f.bak"; echo "updated $f"
done
grep -rlI 'YOUR-GITHUB-USER' --exclude-dir=.git --exclude=set_repo.sh . | while read -r f; do
  sed -i.bak "s#YOUR-GITHUB-USER#${R%%/*}#g" "$f" && rm "$f.bak"; echo "updated $f"
done
echo "Install command for your users:"
echo "  curl -fsSL https://raw.githubusercontent.com/$R/main/install.sh | bash"
