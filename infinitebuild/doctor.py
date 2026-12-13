"""`infinitebuild doctor`: checks everything InfiniteBuild needs and says exactly how to fix
what's missing."""
from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
import sys
from pathlib import Path

OK, WARN, BAD = "✅", "⚠️", "❌"


def _run(cmd: list[str], timeout: float = 8) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)


def _port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def checks() -> list[tuple[str, str, str, str]]:
    """(status, what, detail, how to fix)"""
    from .macapp import load_env
    load_env()
    out = []
    mac = sys.platform == "darwin"
    home = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))

    v = sys.version_info
    out.append((OK if v >= (3, 10) else BAD, "Python", f"{v.major}.{v.minor} at {sys.executable}",
                "run the installer again; it installs Python 3.12"))
    from . import __version__
    from .updater import install_kind, configured
    out.append((OK, "InfiniteBuild", f"{__version__} ({install_kind()} install)", ""))
    out.append((OK if configured() else WARN, "Updates", "from GitHub releases" if configured() else "no update source",
                "maintainers: bash scripts/set_repo.sh <user>/<repo>"))

    adb = os.environ.get("INFINITEBUILD_ADB") or shutil.which("adb")
    if adb and Path(adb).exists():
        code, txt = _run([adb, "version"])
        out.append((OK if code == 0 else BAD, "adb", txt.splitlines()[0] if txt else adb, "reinstall Android platform-tools"))
        code, txt = _run([adb, "devices"])
        n = sum(1 for ln in txt.splitlines()[1:] if ln.strip().endswith("device"))
        out.append((OK if n else WARN, "Android devices", f"{n} running", "start some: infinitebuild up phone:2 (or the app's menu)"))
    else:
        out.append((BAD, "adb", "not found", "run the installer (it installs the Android SDK)"))

    from .plat import IS_WIN, default_sdk, sdk_tool
    backend = os.environ.get("INFINITEBUILD_BACKEND", "avd" if (mac or IS_WIN) else "redroid")
    if backend == "avd":
        sdk = default_sdk()
        emu = sdk_tool(sdk, "emulator", "emulator")
        out.append((OK if emu.exists() else BAD, "Android emulator", str(emu) if emu.exists() else "missing",
                    "run the installer, or: sdkmanager emulator"))
        if emu.exists():
            code, txt = _run([str(emu), "-accel-check"], timeout=20)
            ok = code == 0 and "is installed and usable" in txt
            fix = ("turn on 'Windows Hypervisor Platform' (Settings > Optional features > More Windows features), "
                   "restart, run doctor again" if IS_WIN else "enable virtualization (VT-x / AMD-V) in the BIOS")
            out.append((OK if ok else BAD, "Emulator speed-up (hypervisor)",
                        "usable" if ok else (txt.splitlines()[-1] if txt else "not available"), fix))
        imgs = list((sdk / "system-images").glob("android-*/google_apis*/*/system.img")) if sdk.exists() else []
        out.append((OK if imgs else BAD, "Android system image", f"{len(imgs)} installed",
                    "run the installer (downloads the Android 14 image)"))
        avd = Path(os.environ.get("ANDROID_AVD_HOME", Path.home() / ".android" / "avd"))
        snap = avd / "fleet.avd" / "snapshots" / "fleet-ready"
        out.append((OK if (avd / "fleet.avd").exists() else BAD, "Emulator image 'fleet'",
                    "created" if (avd / "fleet.avd").exists() else "missing", "run the installer"))
        out.append((OK if snap.exists() else WARN, "Fast-boot snapshot", "saved" if snap.exists() else "not saved yet",
                    "infinitebuild prepare --avd fleet (2-4 min, once)"))
        java = shutil.which("java") or (Path(os.environ.get("JAVA_HOME", "")) / "bin" / ("java.exe" if IS_WIN else "java"))
        code, txt = _run([str(java), "-version"]) if java and Path(str(java)).exists() else (1, "")
        out.append((OK if code == 0 else WARN, "Java", (txt.splitlines() or ["missing"])[0],
                    "only needed to create emulators: " + ("winget install Microsoft.OpenJDK.17" if IS_WIN
                                                                     else "brew install openjdk@17")))
    else:
        code, txt = _run(["docker", "info", "--format", "{{.ServerVersion}}"])
        out.append((OK if code == 0 else BAD, "Docker", txt if code == 0 else "not running",
                    "bash scripts/setup_linux.sh"))
        out.append((OK if Path("/dev/binder").exists() or Path("/dev/binderfs").exists() else BAD, "binder kernel module",
                    "loaded" if Path("/dev/binder").exists() or Path("/dev/binderfs").exists() else "missing",
                    "bash scripts/setup_linux.sh (loads binder_linux)"))

    from .network import mitmdump_bin
    mb = mitmdump_bin()
    out.append((OK if mb and Path(mb).exists() else WARN, "API capture (mitmproxy)", mb or "missing",
                "run the installer again (it puts mitmproxy in ~/.infinitebuild-mitm)"))
    pw_default = (Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright" if IS_WIN
                  else Path.home() / ("Library/Caches/ms-playwright" if mac else ".cache/ms-playwright"))
    pw_dir = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or pw_default)
    pw = list(pw_dir.glob("chromium*"))
    out.append((OK if pw else WARN, "Web browsers (Chromium)", "installed" if pw else "missing",
                "python -m playwright install chromium"))
    if mac:
        xcode = Path("/Applications/Xcode.app").exists()
        out.append((OK if xcode else WARN, "iOS simulators (Xcode)", "installed" if xcode else "not installed",
                    "optional: install Xcode from the Mac App Store"))
        if xcode:
            from .ios import _idb_bin
            out.append((OK if _idb_bin() else WARN, "iOS taps/typing (idb)", _idb_bin() or "missing",
                        "brew install facebook/fb/idb-companion && run the installer again"))

    port = int(os.environ.get("INFINITEBUILD_PORT", 8787))
    out.append((OK, "Dashboard port", f"{port} {'free' if _port_free(port) else 'in use (InfiniteBuild running?)'}", ""))
    du = shutil.disk_usage(Path.home())
    gb = du.free / 1e9
    out.append((OK if gb > 20 else WARN if gb > 8 else BAD, "Free disk", f"{gb:.0f} GB",
                "each phone needs ~2 GB; free some space"))
    try:
        if IS_WIN:
            import ctypes

            class _M(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                            ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ae", ctypes.c_ulonglong)]
            m = _M(); m.l = ctypes.sizeof(_M)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            mem = m.total / 1e9
        else:
            mem = (os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")) / 1e9
        out.append((OK if mem >= 16 else WARN, "Memory", f"{mem:.0f} GB (about {max(1, int(mem // 3))} phones at once)",
                    "close other apps or run fewer devices"))
    except (ValueError, OSError, AttributeError):
        pass
    from .claude_code import claude_bin, status
    st = status()
    if claude_bin():
        out.append((OK if st["approved"] else WARN, "Claude Code", "connected, tools pre-approved" if st["approved"] else "found, not connected",
                    "infinitebuild connect-claude"))
    else:
        out.append((WARN, "Claude Code", "not installed", "optional: https://code.claude.com"))
    from .clients import detected
    other = detected()
    if other:
        out.append((OK, "Other AI tools found", ", ".join(other), "infinitebuild connect"))
    return out


def report() -> tuple[str, bool]:
    rows = checks()
    lines = [f"InfiniteBuild doctor · {platform.system()} {platform.machine()}"]
    for st, what, detail, fix in rows:
        lines.append(f"{st} {what}: {detail}" + (f"\n     fix: {fix}" if st != OK and fix else ""))
    bad = sum(1 for r in rows if r[0] == BAD)
    warn = sum(1 for r in rows if r[0] == WARN)
    lines.append("All good." if not bad and not warn else f"{bad} problem(s), {warn} warning(s).")
    return "\n".join(lines), bad == 0
