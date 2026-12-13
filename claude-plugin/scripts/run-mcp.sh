#!/usr/bin/env bash
# Starts InfiniteBuild's MCP server for Claude Code. Settings (Android SDK path, adb, Java) come
# from ~/.infinitebuild/env.json, written by the installer, so nothing needs configuring here.
for c in "${INFINITEBUILD_PYTHON:-}" "$HOME/.infinitebuild-venv/bin/python"; do
  [ -n "$c" ] && [ -x "$c" ] && exec "$c" -m infinitebuild mcp
done
echo "InfiniteBuild isn't installed on this Mac. Install it with the one-line command from its README." >&2
exit 1
