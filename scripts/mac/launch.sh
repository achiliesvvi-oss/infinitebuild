#!/bin/bash
# Run by the downloadable InfiniteBuild.app every time it opens.
#   Set up already  -> start the menu-bar app (from ~/.infinitebuild-venv, which updates itself)
#   First open      -> open Terminal and run the installer shipped inside this signed app; it
#                      downloads the newest release only if its checksum and provenance match
RES="$(cd "$(dirname "$0")" && pwd)"
VENV="${INFINITEBUILD_VENV:-$HOME/.infinitebuild-venv}"
mkdir -p "$HOME/.infinitebuild"
if [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c "import infinitebuild" 2>/dev/null; then
  cd "$HOME/.infinitebuild" || exit 1
  exec "$VENV/bin/python" -m infinitebuild.macapp >> "$HOME/.infinitebuild/app.log" 2>&1
fi
# First run: a visible Terminal window, because setup asks questions and takes 15-20 minutes.
RUN="$(mktemp -t infinitebuild-setup).command"
cat > "$RUN" <<EOF
#!/bin/bash
clear
echo "Setting up InfiniteBuild. This takes 15-20 minutes the first time (mostly downloading Android)."
INFINITEBUILD_SKIP_APP_BUILD=1 bash "$RES/install.sh" && open -a "InfiniteBuild"
rm -f "\$0"
EOF
chmod 700 "$RUN"
open -a Terminal "$RUN"
