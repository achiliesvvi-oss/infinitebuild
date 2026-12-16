"""Connect InfiniteBuild to other AI coding tools besides Claude Code: Cursor, Codex, Windsurf,
VS Code (Copilot), Gemini CLI and the Claude desktop app. Each gets InfiniteBuild's MCP server
in its own config file (a backup is written first). Claude Code uses `connect-claude`.

    infinitebuild connect            # every tool found on this Mac
    infinitebuild connect cursor codex
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

NAME = "infinitebuild"


def server_command() -> tuple[str, list[str]]:
    from .plat import venv_bin
    venv = venv_bin(Path.home() / ".infinitebuild-venv", "infinitebuild")
    if venv.exists():
        return str(venv), ["mcp"]
    found = shutil.which("infinitebuild")
    if found:
        return found, ["mcp"]
    return sys.executable, ["-m", "infinitebuild", "mcp"]


def _home() -> Path:
    return Path(os.environ.get("INFINITEBUILD_CLIENT_HOME", Path.home()))


def _mac_support() -> Path:
    """Where desktop apps keep settings: ~/Library/Application Support (Mac), %APPDATA% (Windows)."""
    if sys.platform == "win32" and not os.environ.get("INFINITEBUILD_CLIENT_HOME"):
        return Path(os.environ.get("APPDATA", _home() / "AppData" / "Roaming"))
    if sys.platform == "linux" and not os.environ.get("INFINITEBUILD_CLIENT_HOME"):
        return _home() / ".config"
    return _home() / "Library" / "Application Support"


# name -> (config file, detection folder, json key holding servers | "toml")
def clients() -> dict[str, tuple[Path, Path, str]]:
    h = _home()
    return {
        "cursor": (h / ".cursor" / "mcp.json", h / ".cursor", "mcpServers"),
        "windsurf": (h / ".codeium" / "windsurf" / "mcp_config.json", h / ".codeium" / "windsurf", "mcpServers"),
        "codex": (h / ".codex" / "config.toml", h / ".codex", "toml"),
        "gemini": (h / ".gemini" / "settings.json", h / ".gemini", "mcpServers"),
        "vscode": (_mac_support() / "Code" / "User" / "mcp.json", _mac_support() / "Code", "servers"),
        "claude-desktop": (_mac_support() / "Claude" / "claude_desktop_config.json", _mac_support() / "Claude", "mcpServers"),
    }


def detected() -> list[str]:
    return [n for n, (_, folder, _) in clients().items() if folder.exists()]


def _backup(f: Path) -> None:
    if f.exists():
        f.with_name(f"{f.name}.infinitebuild-backup-{time.strftime('%Y%m%d-%H%M%S')}").write_text(f.read_text())


def connect_one(name: str) -> str:
    cfg, _, key = clients()[name]
    cmd, args = server_command()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    if key == "toml":
        text = cfg.read_text() if cfg.exists() else ""
        block = (f"[mcp_servers.{NAME}]\ncommand = {json.dumps(cmd)}\nargs = {json.dumps(args)}\n")
        cur = re.search(rf"^\[mcp_servers\.{NAME}\]\n(?:(?!\[).*\n?)*", text, flags=re.M)
        if cur and cur.group(0).strip() == block.strip():
            return f"{name}: already connected"
        if cur:
            new = text[:cur.start()] + block + "\n" + text[cur.end():]
        else:
            new = (text.rstrip() + "\n\n" if text.strip() else "") + block
        if new == text:
            return f"{name}: already connected"
        _backup(cfg)
        cfg.write_text(new)
        return f"{name}: connected ({cfg})"
    try:
        data = json.loads(cfg.read_text()) if cfg.exists() and cfg.read_text().strip() else {}
    except ValueError as e:
        return f"{name}: skipped, {cfg} isn't valid JSON ({e})"
    entry = {"command": cmd, "args": args}
    if name == "vscode":
        entry["type"] = "stdio"
    servers = data.setdefault(key, {})
    if servers.get(NAME) == entry:
        return f"{name}: already connected"
    _backup(cfg)
    servers.pop("droidfleet", None)
    servers[NAME] = entry
    cfg.write_text(json.dumps(data, indent=2) + "\n")
    return f"{name}: connected ({cfg})"


def disconnect_one(name: str) -> str:
    cfg, _, key = clients()[name]
    if not cfg.exists():
        return f"{name}: not connected"
    if key == "toml":
        text = cfg.read_text()
        new = re.sub(rf"^\[mcp_servers\.{NAME}\]\n(?:(?!\[).*\n?)*", "", text, flags=re.M)
        if new != text:
            _backup(cfg)
            cfg.write_text(new)
            return f"{name}: disconnected"
        return f"{name}: not connected"
    data = json.loads(cfg.read_text() or "{}")
    if data.get(key, {}).pop(NAME, None) is None:
        return f"{name}: not connected"
    _backup(cfg)
    cfg.write_text(json.dumps(data, indent=2) + "\n")
    return f"{name}: disconnected"


def connect(names: list[str] | None = None) -> str:
    known = clients()
    names = names or detected()
    if not names:
        return "no AI coding tools found (Cursor, Codex, Windsurf, VS Code, Gemini CLI, Claude desktop app)"
    out = []
    for n in names:
        if n not in known:
            out.append(f"{n}: unknown (choose from {', '.join(known)})")
            continue
        out.append(connect_one(n))
    out.append("Restart those apps to load InfiniteBuild. Claude Code: run infinitebuild connect-claude.")
    return "\n".join(out)
