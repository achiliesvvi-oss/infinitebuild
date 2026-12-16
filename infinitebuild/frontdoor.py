"""Package-manager installs (pip/pipx, Homebrew, Scoop) are a front door to the managed app.

`pipx install infinitebuild`, `brew install infinitebuild` or `scoop install infinitebuild` put an
`infinitebuild` command on PATH. `infinitebuild setup` then downloads the newest *verified* release
(checksum + build provenance, the same checks as the Update button) and runs the normal first-run
setup: Java, the Android SDK, emulators, the menu-bar / tray app and ~/.infinitebuild-venv.

After that there is one copy that matters: the managed app in ~/.infinitebuild-venv, which updates
itself. A front-door command hands every call to it, so the version you run from a terminal, the
one the app runs and the one Claude/Codex run are always the same. Set INFINITEBUILD_NO_HANDOFF=1
to run the package-manager copy itself.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

MANAGED = Path(os.environ.get("INFINITEBUILD_VENV", Path.home() / ".infinitebuild-venv"))
UPGRADE = {
    "homebrew": "brew upgrade infinitebuild",
    "pipx": "pipx upgrade infinitebuild",
    "scoop": "scoop update infinitebuild",
    "pip": "python -m pip install -U infinitebuild",
}


def _within(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def kind(pkg: Path | None = None, prefix: str | None = None) -> str:
    """How this copy was installed: release (managed, self-updating), homebrew, pipx, scoop, pip or source."""
    pkg = (pkg or Path(__file__).parent).resolve()
    prefix = prefix if prefix is not None else sys.prefix
    from .updater import ROOT
    if _within(Path(prefix), MANAGED) or ROOT in pkg.parents:
        return "release"
    s = str(pkg).replace("\\", "/").lower()
    if "site-packages" not in s and "dist-packages" not in s:
        return "source"
    if "/cellar/" in s or "/homebrew/" in s or "/linuxbrew/" in s:
        return "homebrew"
    if "/pipx/venvs/" in s:
        return "pipx"
    if "/scoop/apps/" in s:
        return "scoop"
    return "pip"


def managed_exe() -> Path:
    from .plat import venv_bin
    return venv_bin(MANAGED, "infinitebuild")


def handoff(argv: list[str]) -> None:
    """From a front-door install, run the managed app instead (never returns if it does)."""
    if os.environ.get("INFINITEBUILD_NO_HANDOFF") == "1" or kind() in ("release", "source"):
        return
    if argv[:1] in (["setup"], ["where"]):
        return
    exe = managed_exe()
    if not exe.exists():
        return
    env = {**os.environ, "INFINITEBUILD_NO_HANDOFF": "1"}  # the managed copy must never hand off again
    if sys.platform == "win32":  # no exec on Windows: run it and pass the exit code on
        sys.exit(subprocess.run([str(exe), *argv], env=env).returncode)
    os.execve(str(exe), [str(exe), *argv], env)


def where() -> str:
    exe = managed_exe()
    return (f"this command: {kind()} install ({Path(__file__).parent})\n"
            f"managed app:  {exe if exe.exists() else 'not set up yet — run: infinitebuild setup'}")


def setup(devices: int = 4, log=print) -> int:
    """Download the newest verified release and run the normal first-run setup."""
    from . import updater
    from .policy import allowed
    if not allowed("updates"):
        raise RuntimeError("downloads of new versions are off by policy")
    latest = updater.latest_release()
    if not latest.get("tarball"):
        raise RuntimeError(f"release {latest['version']} has no verified download yet; try again in a few minutes")
    src = updater._fetch(latest["version"], latest["tarball"], log, latest.get("sums", ""))
    updater._relink(src)
    env = {**os.environ, "INFINITEBUILD_RELEASE_INSTALL": "1", "INFINITEBUILD_NO_HANDOFF": "1"}
    if sys.platform == "darwin":
        cmd = ["bash", str(src / "scripts" / "start_mac.sh"), str(devices), "phone"]
    elif sys.platform == "win32":
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(src / "scripts" / "start_windows.ps1"), "-Devices", str(devices)]
    else:
        cmd = ["bash", str(src / "scripts" / "setup_linux.sh")]
    log(f"setting up InfiniteBuild {latest['version']} (Java, Android tools, devices, the app)")
    r = subprocess.run(cmd, env=env)
    if r.returncode == 0 and managed_exe().exists():
        log("\nDone. This `infinitebuild` command now runs the app in ~/.infinitebuild-venv, which updates itself.")
        log("Connect an AI tool:  infinitebuild connect-claude   ·   infinitebuild connect-codex")
    return r.returncode
