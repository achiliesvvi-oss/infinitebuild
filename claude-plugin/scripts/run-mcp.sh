#!/usr/bin/env bash
''':'
# Starts InfiniteBuild's tools for Claude Code. This one file runs as bash (macOS, Linux) and as
# Python (Windows, where Claude Code launches it with InfiniteBuild's own Python).
# Paths (Android SDK, adb, Java) come from ~/.infinitebuild/env.json, written by the installer.
for c in "${INFINITEBUILD_PYTHON:-}" "$HOME/.infinitebuild-venv/bin/python"; do
  # -I: don't put the project folder on Python's path, so a file in it named like one of our modules
  # can't run in place of InfiniteBuild's own code
  [ -n "$c" ] && [ -x "$c" ] && exec "$c" -I -m infinitebuild mcp
done
echo "InfiniteBuild isn't installed on this computer. Install it with the one-line command from its README." >&2
exit 1
':'''
import os
import sys

try:
    from infinitebuild.__main__ import main
except ImportError:
    sys.stderr.write("InfiniteBuild isn't installed on this computer. Install it with the command from its README.\n")
    sys.exit(1)
sys.argv = ["infinitebuild", "mcp"]
main()
