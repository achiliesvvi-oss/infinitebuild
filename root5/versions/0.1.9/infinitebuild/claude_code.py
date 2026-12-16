"""Connect InfiniteBuild to Claude Code.

`infinitebuild connect-claude` installs the `infinitebuild` plugin (its MCP server + skills) and, in
the project you run it from, sets how much Claude may do without asking:

    --approve standard  (default) in THIS project: Claude may look at and drive emulators, run tests and
                        prove tickets without a prompt each time. It still asks before anything that sends
                        data off this computer (share links, bug filing, load tests), runs your dev tools
                        directly (dev server, Gradle settings, CI), uses a device shell, or makes a
                        control link. Written to <project>/.claude/settings.local.json (not committed).
    --approve none      nothing pre-approved: Claude Code asks before every InfiniteBuild tool
    --approve all       every tool pre-approved (the old behaviour); only for a machine you trust it on
    --scope user        write the approvals for every project instead (~/.claude/settings.json)

The safety policy (policy.py) applies on top of this: a tool the policy blocks stays blocked even
if Claude Code would allow it. Settings files are backed up before they're changed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

PLUGIN = "infinitebuild"
MARKETPLACE = "infinitebuild"
SERVER = "infinitebuild"
PREFIX = f"mcp__plugin_{PLUGIN}_{SERVER}__"
TOOL_RULE = f"{PREFIX}*"      # every tool of the plugin's MCP server
# always asked, whatever the tier: they send data off this computer or give someone control
ASK_TOOLS = ["file_bug", "share_link", "remote_control_link", "load_test", "push_test"]
ASK_RULES = [PREFIX + t for t in ASK_TOOLS]
TIERS = ("standard", "none", "all")


def tool_names() -> list[str]:
    src = (Path(__file__).parent / "mcp_server.py").read_text()
    return re.findall(r"@tool\(\)\nasync def (\w+)\(", src)


def tier_rules(tier: str) -> tuple[list[str], list[str]]:
    """(allow, ask) permission rules for a tier."""
    from .policy import GROUPS
    if tier == "none":
        return [], []
    if tier == "all":
        return [TOOL_RULE], list(ASK_RULES)
    careful = set(ASK_TOOLS) | GROUPS["outbound"] | GROUPS["host"] | GROUPS["device_shell"]
    allow = [PREFIX + t for t in tool_names() if t not in careful]
    ask = sorted({PREFIX + t for t in careful})
    return allow, ask


def project_settings(project: str | Path | None = None) -> Path:
    return Path(project or os.getcwd()).resolve() / ".claude" / "settings.local.json"


def _looks_like_project(d: Path) -> bool:
    return d != Path.home().resolve() and any((d / m).exists() for m in (
        ".git", "package.json", "build.gradle", "build.gradle.kts", "settings.gradle", "pubspec.yaml",
        "pyproject.toml", "Podfile", "app.json", ".claude"))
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
                   remove_ask: list[str] | None = None, f: Path | None = None) -> str:
    f = f or settings_file()
    if f.exists():
        try:
            data = json.loads(f.read_text() or "{}")
        except ValueError as e:
            raise RuntimeError(f"{f} isn't valid JSON ({e}); fix it and try again") from e
        backup = f.with_name(f"{f.name}.infinitebuild-backup-{time.strftime('%Y%m%d-%H%M%S')}")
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


def connect(approve: str = "standard", scope: str = "project", project: str | None = None) -> str:
    if approve is True:
        approve = "standard"
    elif approve is False:
        approve = "none"
    if approve not in TIERS:
        raise RuntimeError(f"--approve is one of {', '.join(TIERS)}")
    claude = claude_bin()
    if not claude:
        raise RuntimeError("Claude Code isn't installed (https://code.claude.com/docs). Install it, then connect again")
    target = settings_file() if scope == "user" else project_settings(project)
    if approve != "none" and scope != "user" and not _looks_like_project(target.parent.parent):
        raise RuntimeError(f"{target.parent.parent} doesn't look like a project. Run this inside your app's folder, "
                           "use --approve none, or --scope user to set approvals for every project")
    root = marketplace_root()
    lines = []
    for old in ("droidfleet", "infinitebuild"):  # an older hand-added server would give Claude every tool twice
        _run([claude, "mcp", "remove", old, "-s", "user"])
    code, out = _run([claude, "plugin", "marketplace", "add", str(root)])
    if code and "already" not in out.lower():
        raise RuntimeError(f"adding the marketplace failed: {out[-400:]}")
    _run([claude, "plugin", "marketplace", "update", MARKETPLACE])
    code, out = _run([claude, "plugin", "install", f"{PLUGIN}@{MARKETPLACE}", "--scope", "user"])
    if code and "already installed" not in out.lower():
        raise RuntimeError(f"installing the plugin failed: {out[-400:]}")
    lines.append("✅ Claude Code: InfiniteBuild plugin installed (restart open sessions, or run /reload-plugins)")
    if sys.platform == "win32":
        lines.append(_windows_runner())
    # take out anything an earlier connect set, then write this tier
    all_ours = [TOOL_RULE] + [PREFIX + t for t in tool_names()] + OLD_RULES
    allow, ask = tier_rules(approve)
    if approve == "none":
        res = _edit_settings([], all_ours, remove_ask=all_ours, f=target)
        lines.append(f"✅ nothing pre-approved: Claude Code asks before each InfiniteBuild tool ({res})")
    else:
        res = _edit_settings(allow, all_ours, add_ask=ask, remove_ask=all_ours, f=target)
        where = "every project" if scope == "user" else f"this project ({target.parent.parent.name})"
        if approve == "all":
            lines.append(f"⚠️ every InfiniteBuild tool pre-approved for {where}: {res}")
        else:
            lines.append(f"✅ {len(allow)} tools pre-approved for {where}: look at and drive emulators, run tests, "
                         f"prove tickets ({res})")
        lines.append("Claude Code still asks before: " + ", ".join(t.replace(PREFIX, "") for t in ask) +
                     ", and before anything outside InfiniteBuild (shell commands, file edits).")
    from .policy import describe
    lines.append(describe().splitlines()[0] + " — `infinitebuild policy` to see or change it")
    return "\n".join(lines)


def _windows_runner() -> str:
    """On Windows the plugin starts InfiniteBuild with its own Python (there may be no bash):
    remember that Python in a user environment variable the plugin reads."""
    py = Path(sys.executable)
    os.environ["INFINITEBUILD_MCP_RUNNER"] = str(py)
    r = subprocess.run(["setx", "INFINITEBUILD_MCP_RUNNER", str(py)], capture_output=True, text=True)
    return ("✅ Windows: Claude Code will start InfiniteBuild with " + str(py) + " (restart Claude Code once)"
            if r.returncode == 0 else "⚠️ couldn't set INFINITEBUILD_MCP_RUNNER: " + (r.stderr or r.stdout).strip())


def disconnect(project: str | None = None) -> str:
    claude = claude_bin()
    out = []
    if claude:
        _run([claude, "plugin", "uninstall", f"{PLUGIN}@{MARKETPLACE}", "--scope", "user"])
        _run([claude, "plugin", "marketplace", "remove", MARKETPLACE])
        out.append("removed the plugin from Claude Code")
    ours = [TOOL_RULE] + [PREFIX + t for t in tool_names()] + OLD_RULES
    out.append("user settings: " + _edit_settings([], ours, remove_ask=ours))
    pf = project_settings(project)
    if pf.exists():
        out.append("this project: " + _edit_settings([], ours, remove_ask=ours, f=pf))
    return "\n".join(out)


def status() -> dict:
    f = settings_file()
    try:
        allow = json.loads(f.read_text()).get("permissions", {}).get("allow", [])
    except (OSError, ValueError):
        allow = []
    proj = []
    try:
        proj = json.loads(project_settings().read_text()).get("permissions", {}).get("allow", [])
    except (OSError, ValueError):
        pass
    return {"claude_code": bool(claude_bin()), "approved": TOOL_RULE in allow,
            "approved_here": sum(r.startswith(PREFIX) for r in proj)}
