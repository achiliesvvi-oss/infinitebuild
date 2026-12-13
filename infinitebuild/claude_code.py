"""Connect InfiniteBuild to Claude Code natively.

`infinitebuild connect-claude` (or "Connect to Claude Code…" in the menu bar):
  1. registers this InfiniteBuild folder as a Claude Code plugin marketplace and installs the
     `infinitebuild` plugin (its MCP server + skills), for every project on this Mac
  2. pre-approves InfiniteBuild's tools in ~/.claude/settings.json, so Claude can tap, type,
     install, test and read API calls without a permission prompt for each one
     (a backup of the settings file is written first)

Only InfiniteBuild's own tools are pre-approved. Claude Code still asks before anything
else, such as shell commands or file edits outside what you've allowed.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PLUGIN = "infinitebuild"
MARKETPLACE = "infinitebuild"
SERVER = "infinitebuild"
TOOL_RULE = f"mcp__plugin_{PLUGIN}_{SERVER}__*"      # every tool of the plugin's MCP server
# tools that post things other people can see: Claude Code asks you each time, even though the
# rest of InfiniteBuild is pre-approved
ASK_TOOLS = ["file_bug", "share_link", "remote_control_link"]
ASK_RULES = [f"mcp__plugin_{PLUGIN}_{SERVER}__{t}" for t in ASK_TOOLS]
OLD_RULES = ["mcp__infinitebuild__*", "mcp__infinitebuild", "mcp__droidfleet__*", "mcp__droidfleet"]


def settings_file() -> Path:
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
    return base / "settings.json"


def claude_bin() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    for c in ("~/.claude/local/claude", "~/.local/bin/claude", "/opt/homebrew/bin/claude",
              "/usr/local/bin/claude", "~/.npm-global/bin/claude",
              "~/.local/bin/claude.exe", "~/AppData/Roaming/npm/claude.cmd", "~/AppData/Local/Programs/claude/claude.exe"):
        p = Path(c).expanduser()
        if p.exists():
            return str(p)
    return None


def marketplace_root() -> Path:
    """The folder that holds .claude-plugin/marketplace.json: the installed version
    (~/InfiniteBuild/current, which follows updates) or this source checkout."""
    from .updater import ROOT
    for cand in (ROOT / "current", Path(__file__).resolve().parents[1]):
        if (cand / ".claude-plugin" / "marketplace.json").exists():
            return cand
    raise RuntimeError("couldn't find the InfiniteBuild plugin files (.claude-plugin/marketplace.json)")


def _run(args: list[str]) -> tuple[int, str]:
    r = subprocess.run(args, capture_output=True, text=True, timeout=180)
    return r.returncode, (r.stdout + r.stderr).strip()


def _edit_settings(add: list[str], remove: list[str], add_ask: list[str] | None = None,
                   remove_ask: list[str] | None = None) -> str:
    f = settings_file()
    if f.exists():
        try:
            data = json.loads(f.read_text() or "{}")
        except ValueError as e:
            raise RuntimeError(f"{f} isn't valid JSON ({e}); fix it and try again") from e
        backup = f.with_name(f"settings.json.infinitebuild-backup-{time.strftime('%Y%m%d-%H%M%S')}")
        backup.write_text(f.read_text())
    else:
        data, backup = {}, None
        f.parent.mkdir(parents=True, exist_ok=True)
    perms = data.setdefault("permissions", {})
    allow = perms.setdefault("allow", [])
    before = (list(allow), list(perms.get("ask", [])))
    allow[:] = [r for r in allow if r not in remove]
    for r in add:
        if r not in allow:
            allow.append(r)
    if add_ask or remove_ask:
        ask = perms.setdefault("ask", [])
        ask[:] = [r for r in ask if r not in (remove_ask or [])]
        for r in add_ask or []:
            if r not in ask:
                ask.append(r)
        if not ask:
            perms.pop("ask")
    if (list(allow), list(perms.get("ask", []))) == before:
        if backup:
            backup.unlink()
        return "permissions already set"
    f.write_text(json.dumps(data, indent=2) + "\n")
    return f"updated {f}" + (f" (backup: {backup.name})" if backup else "")


def connect(approve: bool = True) -> str:
    claude = claude_bin()
    if not claude:
        raise RuntimeError("Claude Code isn't installed (https://code.claude.com/docs). Install it, then connect again")
    root = marketplace_root()
    lines = []
    # an older hand-added server would give Claude every tool twice
    for old in ("droidfleet", "infinitebuild"):
        _run([claude, "mcp", "remove", old, "-s", "user"])
    code, out = _run([claude, "plugin", "marketplace", "add", str(root)])
    if code and "already" not in out.lower():
        raise RuntimeError(f"adding the marketplace failed: {out[-400:]}")
    _run([claude, "plugin", "marketplace", "update", MARKETPLACE])
    code, out = _run([claude, "plugin", "install", f"{PLUGIN}@{MARKETPLACE}", "--scope", "user"])
    if code and "already installed" not in out.lower():
        raise RuntimeError(f"installing the plugin failed: {out[-400:]}")
    lines.append("✅ Claude Code: InfiniteBuild plugin installed for all your projects "
                 "(restart open Claude Code sessions, or run /reload-plugins)")
    if sys.platform == "win32":
        lines.append(_windows_runner())
    if approve:
        lines.append("✅ " + _edit_settings([TOOL_RULE], OLD_RULES, add_ask=ASK_RULES) +
                     f": InfiniteBuild tools are pre-approved ({TOOL_RULE})")
    lines.append("Claude Code still asks before anything outside InfiniteBuild (shell commands, file edits), "
                 "and before filing bugs or making public share links.")
    return "\n".join(lines)


def _windows_runner() -> str:
    """On Windows the plugin starts InfiniteBuild with its own Python (there may be no bash):
    remember that Python in a user environment variable the plugin reads."""
    py = Path(sys.executable)
    os.environ["INFINITEBUILD_MCP_RUNNER"] = str(py)
    r = subprocess.run(["setx", "INFINITEBUILD_MCP_RUNNER", str(py)], capture_output=True, text=True)
    return ("✅ Windows: Claude Code will start InfiniteBuild with " + str(py) + " (restart Claude Code once)"
            if r.returncode == 0 else "⚠️ couldn't set INFINITEBUILD_MCP_RUNNER: " + (r.stderr or r.stdout).strip())


def disconnect() -> str:
    claude = claude_bin()
    out = []
    if claude:
        _run([claude, "plugin", "uninstall", f"{PLUGIN}@{MARKETPLACE}", "--scope", "user"])
        _run([claude, "plugin", "marketplace", "remove", MARKETPLACE])
        out.append("removed the plugin from Claude Code")
    out.append(_edit_settings([], [TOOL_RULE] + OLD_RULES, remove_ask=ASK_RULES))
    return "\n".join(out)


def status() -> dict:
    f = settings_file()
    try:
        allow = json.loads(f.read_text()).get("permissions", {}).get("allow", [])
    except (OSError, ValueError):
        allow = []
    return {"claude_code": bool(claude_bin()), "approved": TOOL_RULE in allow}
