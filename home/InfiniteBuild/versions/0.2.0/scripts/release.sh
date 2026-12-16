#!/usr/bin/env bash
# Publish a new version:
#   bash scripts/release.sh 0.3.0 "Faster boot, new KDS profile"
# This tags the version and pushes it. GitHub then runs every test suite and, only if they
# all pass, publishes the release. Installed apps offer it within a day ("Check for updates"
# in the menu bar shows it at once). A failed test means nothing reaches your users.
set -euo pipefail
cd "$(dirname "$0")/.."
V="${1:?usage: release.sh VERSION NOTES}"; NOTES="${2:-Improvements and fixes.}"
[[ "$V" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "version must look like 1.2.3"; exit 1; }
grep -q 'achiliesvvi-oss' infinitebuild/updater.py && { echo "run scripts/set_repo.sh <github-user>/<repo> first"; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "commit your changes first (git status shows them)"; exit 1; }
git rev-parse -q --verify "refs/tags/v$V" >/dev/null && { echo "v$V already exists"; exit 1; }

sed -i.bak "s/^__version__ = .*/__version__ = \"$V\"/" infinitebuild/__init__.py && rm infinitebuild/__init__.py.bak
sed -i.bak "s/\"version\": *\"[0-9.]*\"/\"version\": \"$V\"/" claude-plugin/.claude-plugin/plugin.json && rm claude-plugin/.claude-plugin/plugin.json.bak
git commit -qam "InfiniteBuild $V"
git tag -a "v$V" -m "$NOTES"
git push -q origin HEAD "v$V"
SLUG="$(git remote get-url origin | sed -E -e 's#^(git@github.com:|https://github.com/)##' -e 's#[.]git$##')"
echo "Pushed v$V. GitHub is testing it now; it's released when the 'Release' workflow turns green:"
echo "  https://github.com/$SLUG/actions"
