"""Connect InfiniteBuild to OpenAI's Codex (CLI, IDE extension and ChatGPT desktop app share one config).

`infinitebuild connect-codex` runs `codex mcp add infinitebuild -- <this python> -I -m infinitebuild mcp`.
Codex then starts InfiniteBuild's MCP server on your computer, with the same tools, policy profiles,
approvals, audit log and kill switch as with Claude.
"""
from __future__ import annotations

import shutil
import subprocess
import sys

NAME = "infinitebuild"


def _codex() -> str:
    c = shutil.which("codex")
    if not c:
        raise RuntimeError("Codex isn't installed. Install it (npm install -g @openai/codex), then run this again.")
    return c


def command() -> list[str]:
    # -I: the project folder Codex runs in can't shadow InfiniteBuild's modules
    return [sys.executable, "-I", "-m", "infinitebuild", "mcp"]


def connect() -> str:
    c = _codex()
    subprocess.run([c, "mcp", "remove", NAME], capture_output=True, text=True)   # replace an older entry
    r = subprocess.run([c, "mcp", "add", NAME, "--", *command()], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("codex mcp add failed: " + (r.stderr or r.stdout).strip()[-400:])
    return ("InfiniteBuild is connected to Codex (CLI, IDE extension and the ChatGPT desktop app share this).\n"
            "Restart Codex, type /mcp to check it's there, then ask e.g. \"start 4 phones and open my app\".")


def disconnect() -> str:
    r = subprocess.run([_codex(), "mcp", "remove", NAME], capture_output=True, text=True)
    return "InfiniteBuild removed from Codex" if r.returncode == 0 else (r.stderr or r.stdout).strip()
