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


CREATE_NEW_PROCESS_GROUP, DETACHED_PROCESS, CREATE_NEW_CONSOLE, CREATE_NO_WINDOW = 0x200, 0x8, 0x10, 0x08000000


def detached(win: bool = IS_WIN) -> dict:
    """Popen keyword arguments for a background process that outlives this one.
    Windows: a hidden console, NOT DETACHED_PROCESS. With no console at all, the Android emulator's own
    helpers (qemu-system-...-headless.exe, netsimd) each opened a new, visible console window; and
    Windows ignores CREATE_NO_WINDOW when DETACHED_PROCESS is set. A hidden console is inherited."""
    if win:
        return {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW}
    return {"start_new_session": True}


def hidden_flags(flags: int) -> int:
    """Flags for a child of a process that has no console (the tray app, an MCP server started by an
    AI app): hide its console instead of letting Windows pop up a new window for adb, git, etc."""
    if flags & (DETACHED_PROCESS | CREATE_NEW_CONSOLE):
        return flags
    return flags | CREATE_NO_WINDOW


def hide_console_windows() -> bool:
    """On Windows, when this process has no console of its own, start every child with a hidden one.
    A process run from a terminal keeps showing its children's output there."""
    if not IS_WIN or getattr(subprocess.Popen, "_ib_hidden", False):
        return False
    try:
        import ctypes
        if ctypes.windll.kernel32.GetConsoleWindow():  # type: ignore[attr-defined]
            return False
    except Exception:  # noqa: BLE001
        return False
    orig = subprocess.Popen.__init__

    def init(self, *args, **kw):
        kw["creationflags"] = hidden_flags(kw.get("creationflags", 0) or 0)
        orig(self, *args, **kw)

    subprocess.Popen.__init__ = init  # asyncio's subprocesses go through Popen too
    subprocess.Popen._ib_hidden = True  # type: ignore[attr-defined]
    return True


hide_console_windows()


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
