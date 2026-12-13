#!/bin/bash
# One-time: turn this folder into a Git repo ready for GitHub.
#   bash scripts/publish.sh                          # local repo + first commit
#   bash scripts/publish.sh git@github.com:you/infinitebuild.git   # ...and push it
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d github ] && { mkdir -p .github; cp -R github/. .github/ && rm -rf github; echo "moved GitHub templates and CI into .github/"; }
rm -rf infinitebuild.egg-info ci  # ci/ was an old copy of docs/examples/your-app-ci.yml
[ -d .git ] || git init -b main
git add -A
git -c user.name="${GIT_AUTHOR_NAME:-$(git config user.name || echo InfiniteBuild)}" \
    -c user.email="${GIT_AUTHOR_EMAIL:-$(git config user.email || echo dev@infinitebuild.local)}" \
    commit -m "InfiniteBuild: initial open-source release" || echo "nothing new to commit"
if [ -n "${1:-}" ]; then
  git remote get-url origin >/dev/null 2>&1 || git remote add origin "$1"
  git push -u origin main
fi
echo "Done. $(git log --oneline | wc -l | tr -d ' ') commit(s) on main."
