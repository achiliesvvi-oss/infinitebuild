"""Keep the computer usable: start only as many emulators as fit in memory, and pause idle ones.

* Memory budget: an Android emulator really uses its guest memory plus ~1.3 GB (software graphics,
  the emulator itself), about 3 GB for a phone. Before starting more, InfiniteBuild checks the
  computer's free memory and starts only as many as fit, leaving room for everything else.
  INFINITEBUILD_IGNORE_MEMORY=1 turns the check off.
* Idle pause: an emulator nobody has used for `idle_pause_minutes` (config, default 10; 0 = never)
  is paused: 0% CPU, memory kept. Any tool, test or dashboard action that uses it resumes it first.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

EMULATOR_OVERHEAD_MB = 1300   # measured on top of -memory: swiftshader buffers, qemu, snapshot pages
RESERVE_MB = 3072             # always left for the OS and the user's other apps
MAX_SHARE = 0.7               # never plan more than 70% of physical memory for emulators
DEFAULT_IDLE_MINUTES = 5          # idle this long: paused (0% CPU, memory kept, wakes in ~1 s)
DEFAULT_STOP_MINUTES = 15         # idle this long: stopped (0 CPU, 0 memory, boots from snapshot when used)


def memory_mb() -> tuple[int, int]:
    """(total, available) physical memory in MB; (0, 0) if unknown."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("tpf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong),
                            ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ave", ctypes.c_ulonglong)]
            m = MS()
            m.len = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))  # type: ignore[attr-defined]
            return int(m.total // 2**20), int(m.avail // 2**20)
        if sys.platform == "darwin":
            import subprocess
            total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout)
            vm = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
            page = 16384 if "16384" in vm.splitlines()[0] else 4096
            pages = {k.strip(): int(v.strip(" .")) for k, v in (ln.split(":") for ln in vm.splitlines()[1:] if ":" in ln)
                     if v.strip(" .").isdigit()}
            free = sum(pages.get(k, 0) for k in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"))
            return total // 2**20, free * page // 2**20
        info = {}
        for ln in Path("/proc/meminfo").read_text().splitlines():
            k, v = ln.split(":", 1)
            info[k] = int(v.split()[0]) // 1024
        return info.get("MemTotal", 0), info.get("MemAvailable", 0)
    except Exception:  # noqa: BLE001
        return 0, 0


def per_emulator_mb(guest_mb: int) -> int:
    return guest_mb + EMULATOR_OVERHEAD_MB


def emulators_that_fit(guest_mb: int, wanted: int, running: int = 0) -> tuple[int, str]:
    """How many more emulators to start now, and why fewer (empty if all fit)."""
    if os.environ.get("INFINITEBUILD_IGNORE_MEMORY") == "1":
        return wanted, ""
    forced = os.environ.get("INFINITEBUILD_FAKE_MEMORY")  # tests: "total,available" in MB
    total, avail = tuple(int(x) for x in forced.split(",")) if forced else memory_mb()
    if not total:
        return wanted, ""
    each = per_emulator_mb(guest_mb)
    by_free = (avail - RESERVE_MB) // each
    by_share = int(total * MAX_SHARE) // each - running
    n = max(0, min(wanted, by_free, by_share))
    if n >= wanted:
        return wanted, ""
    why = (f"this computer has {total / 1024:.0f} GB of memory with {avail / 1024:.1f} GB free; each emulator needs "
           f"about {each / 1024:.1f} GB, so starting {n} of {wanted}" + (" (none)" if n == 0 else "")
           + ". Close other apps or stop devices to make room, or set INFINITEBUILD_IGNORE_MEMORY=1")
    return n, why


# ---------------------------------------------------------------- activity ---

def _home() -> Path:
    return Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))


_last_write: dict[str, float] = {}


def touch(serial: str) -> None:
    """Something used this device just now (throttled: a file write at most every 20 s per device)."""
    now = time.time()
    if now - _last_write.get(serial, 0) < 20:
        return
    _last_write[serial] = now
    f = _home() / "activity.json"
    try:
        d = json.loads(f.read_text()) if f.exists() else {}
    except (OSError, ValueError):
        d = {}
    d[serial] = now
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(d))
        tmp.replace(f)
    except OSError:
        pass


def last_used() -> dict[str, float]:
    try:
        return json.loads((_home() / "activity.json").read_text())
    except (OSError, ValueError):
        return {}


def _cfg_minutes(key: str, default: float) -> float:
    try:
        from .images import load_config
        return float(load_config().get(key, default))
    except (TypeError, ValueError):
        return default


def idle_minutes() -> float:
    return _cfg_minutes("idle_pause_minutes", DEFAULT_IDLE_MINUTES)


def stop_minutes() -> float:
    return _cfg_minutes("idle_stop_minutes", DEFAULT_STOP_MINUTES)


def idle_emulators(serials: list[str], now: float | None = None, minutes: float | None = None,
                   first_seen: dict[str, float] | None = None) -> list[str]:
    """Emulators (not real phones, not web/iOS) unused for longer than the idle limit."""
    minutes = idle_minutes() if minutes is None else minutes
    if minutes <= 0:
        return []
    now = now or time.time()
    used = last_used()
    seen = first_seen if first_seen is not None else {}
    out = []
    for s in serials:
        if not s.startswith("emulator-"):
            continue
        seen.setdefault(s, now)
        if now - max(used.get(s, 0), seen[s]) > minutes * 60:
            out.append(s)
    return out


def idle_paused() -> set[str]:
    """Devices the idle pauser paused (a person's own pauses aren't in here)."""
    try:
        return set(json.loads((_home() / "idle_paused.json").read_text()))
    except (OSError, ValueError):
        return set()


def set_idle_paused(add: list[str] | None = None, remove: list[str] | None = None) -> None:
    cur = (idle_paused() | set(add or [])) - set(remove or [])
    try:
        (_home() / "idle_paused.json").write_text(json.dumps(sorted(cur)))
    except OSError:
        pass


async def pause_idle(first_seen: dict[str, float], log=lambda m: None) -> list[str]:
    """One pass of the idle pauser (the desktop app runs it every minute)."""
    from . import fleet
    from .backends import AvdBackend, paused_serials
    running = [s for s in await fleet.serials() if s not in paused_serials()]
    from .realdev import maybe_real
    idle = [s for s in idle_emulators(running, first_seen=first_seen) if not maybe_real(s)]
    if not idle:
        return []
    n = await AvdBackend.pause(AvdBackend.__new__(AvdBackend), idle)
    if n:
        set_idle_paused(add=idle)
        log(f"Paused {n} idle emulator(s) to save CPU; they wake up when used")
    return idle


def defender_paths() -> list[str]:
    """Folders Microsoft Defender re-scans constantly while emulators run and apps build: the
    Android SDK, the emulators' disk images and snapshots, and Gradle's cache. Only folders that exist."""
    home = Path.home()
    from .plat import default_sdk
    cands = [default_sdk(), Path(os.environ.get("ANDROID_AVD_HOME", home / ".android" / "avd")), home / ".gradle"]
    return [str(p) for p in cands if p.exists()]


def defender_command(paths: list[str]) -> list[str]:
    """An elevated PowerShell that adds the exclusions (Windows shows its admin prompt)."""
    quoted = ",".join("'" + p.replace("'", "''") + "'" for p in paths)
    inner = f"Add-MpPreference -ExclusionPath {quoted}; Write-Host 'Done'; Start-Sleep 2"
    inner = inner.replace("`", "``").replace("$", "`$").replace('"', '`"')  # literal inside "..."
    return ["powershell", "-NoProfile", "-Command",
            "Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile','-Command',\"" + inner + "\""]


# ------------------------------------------------- stopped ("sleeping") emulators ---

def sleeping() -> dict[str, dict]:
    """Emulators stopped for being idle: serial -> {index, profile, since}. Used = booted again."""
    try:
        return json.loads((_home() / "sleeping.json").read_text())
    except (OSError, ValueError):
        return {}


def _set_sleeping(d: dict) -> None:
    try:
        (_home() / "sleeping.json").write_text(json.dumps(d, indent=1))
    except OSError:
        pass


async def _profile_of(serial: str) -> str:
    from .backends import AvdBackend
    from .device import ADB, run
    base = os.environ.get("INFINITEBUILD_AVD", "fleet")
    try:
        name = (await run(ADB, "-s", serial, "emu", "avd", "name", timeout=10)).decode().split()[0]
    except Exception:  # noqa: BLE001
        return "phone"
    _ = AvdBackend
    return name[len(base) + 1:] if name.startswith(base + "-") else "phone"


async def stop_idle(first_seen: dict[str, float], log=lambda m: None) -> list[str]:
    """Stop emulators idle past idle_stop_minutes: their memory goes back to the computer."""
    minutes = stop_minutes()
    if minutes <= 0:
        return []
    from . import fleet
    from .backends import AvdBackend, _paused_update
    from .device import ADB, run
    from .realdev import maybe_real
    running = await fleet.serials(include_paused=True)
    idle = [s for s in idle_emulators(running, minutes=minutes, first_seen=first_seen) if not maybe_real(s)]
    if not idle:
        return []
    d = sleeping()
    for s in idle:
        port = int(s.split("-")[1])
        d[s] = {"index": (port - AvdBackend.FIRST_CONSOLE) // 2, "profile": await _profile_of(s), "since": time.time()}
        await run(ADB, "-s", s, "emu", "kill", check=False, timeout=20)
    _set_sleeping(d)
    _paused_update(remove=idle)
    set_idle_paused(remove=idle)
    log(f"Stopped {len(idle)} idle emulator(s) to free memory; they start again when used")
    return idle


async def wake(serials: list[str], log=lambda m: None) -> list[str]:
    """Boot stopped emulators again (from their snapshot) if something asks for them."""
    d = sleeping()
    want = [s for s in serials if s in d]
    if not want:
        return []
    from .backends import AvdBackend
    from .fleet import gather_limited
    b = AvdBackend()
    n, why = emulators_that_fit(b.memory_mb, len(want))
    if why:
        log(why)
    go = want[:n]
    res = await gather_limited((b.start(d[s]["index"], d[s].get("profile", "phone")) for s in go), 4)
    woke = [s for s, r in zip(go, res) if isinstance(r, str)]
    for s in woke:
        d.pop(s, None)
    _set_sleeping(d)
    if woke:
        touch_all(woke)
    return woke


def touch_all(serials: list[str]) -> None:
    for s in serials:
        _last_write.pop(s, None)
        touch(s)
