"""The few things that differ between macOS, Linux and Windows, in one place."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
EXE = ".exe" if IS_WIN else ""


def venv_bin(venv: Path, name: str) -> Path:
    """<venv>/bin/name on macOS/Linux, <venv>\\Scripts\\name.exe on Windows."""
    if IS_WIN:
        return venv / "Scripts" / (name if name.endswith((".exe", ".cmd", ".bat")) else name + ".exe")
    return venv / "bin" / name


def default_sdk() -> Path:
    if os.environ.get("ANDROID_HOME"):
        return Path(os.environ["ANDROID_HOME"])
    if os.environ.get("ANDROID_SDK_ROOT"):
        return Path(os.environ["ANDROID_SDK_ROOT"])
    if IS_WIN:
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Android" / "Sdk"
    if IS_MAC:
        return Path.home() / "Library" / "Android" / "sdk"
    return Path.home() / "Android" / "Sdk"


def sdk_tool(sdk: Path, *parts: str) -> Path:
    """emulator/emulator, platform-tools/adb ... with .exe on Windows."""
    p = sdk.joinpath(*parts)
    return p.with_name(p.name + EXE) if IS_WIN and not p.suffix else p


def cmd_for(program: str | os.PathLike) -> list[str]:
    """How to run a program: Python scripts (the test fakes) run through this Python on Windows,
    where a #! line means nothing."""
    p = str(program)
    if p.endswith(".py"):
        return [sys.executable, p]
    return [p]


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if IS_WIN:
        # os.kill(pid, 0) would END the process on Windows, so ask the OS instead
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def kill(pid: int, tree: bool = False) -> None:
    """Stop a process (and, with tree=True, everything it started)."""
    if not pid:
        return
    if IS_WIN:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"] + (["/T"] if tree else []),
                       capture_output=True)
        return
    import signal
    try:
        if tree:
            os.killpg(pid, signal.SIGTERM)
        else:
            os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def detached() -> dict:
    """Popen keyword arguments for a background process that outlives this one."""
    if IS_WIN:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200) | getattr(subprocess, "DETACHED_PROCESS", 0x8)
        return {"creationflags": flags | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {"start_new_session": True}


def kill_later(pid: int, seconds: float, also_delete: str | None = None) -> None:
    """Stop a process after a delay, even if InfiniteBuild has quit by then."""
    code = ("import sys,time,os;time.sleep(float(sys.argv[1]));"
            "from infinitebuild.plat import kill;kill(int(sys.argv[2]))\n"
            "p=sys.argv[3] if len(sys.argv)>3 else ''\n"
            "if p:\n try: os.remove(p)\n except OSError: pass")
    args = [sys.executable, "-c", code, str(seconds), str(pid)] + ([also_delete] if also_delete else [])
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **detached())


@contextmanager
def file_lock(path: Path):
    """An exclusive lock between processes (fcntl on macOS/Linux, msvcrt on Windows)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as f:
        if IS_WIN:
            import msvcrt
            import time
            f.seek(0)
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
            try:
                yield
            finally:
                f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


def which(name: str, extra: list[str] | None = None) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for c in extra or []:
        p = Path(os.path.expandvars(os.path.expanduser(c)))
        if p.exists():
            return str(p)
    return None


def default_backend() -> str:
    """Docker Android (redroid) needs a Linux kernel module; macOS and Windows use the official emulator."""
    return os.environ.get("INFINITEBUILD_BACKEND") or ("redroid" if sys.platform.startswith("linux") else "avd")


def docker_bridge_ip() -> str:
    """The host's address on Docker's default bridge (what Android containers reach the host by), so
    services for them listen there instead of on every network interface."""
    import re as _re
    import subprocess as _sp
    try:
        out = _sp.run(["ip", "-4", "addr", "show", "docker0"], capture_output=True, text=True, timeout=5).stdout
        m = _re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out)
        if m:
            return m.group(1)
    except (OSError, _sp.SubprocessError):
        pass
    return os.environ.get("INFINITEBUILD_BRIDGE_IP", "")
