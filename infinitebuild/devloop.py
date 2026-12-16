"""Fast app iteration on the fleet (React Native & Expo; plain Android for the build part).

The rule: JavaScript changes never need a new APK.
  * JS-only change     -> Metro pushes it (Fast Refresh) / one reload: ~1 s on every device
  * native change      -> fast incremental Gradle build for the emulator's CPU only,
                          then a delta install (--fastdeploy) in parallel
  * nothing native new -> APK install skipped entirely

`app_update()` applies that rule automatically: it fingerprints everything that
ends up in the APK's native side (android/, native deps, app config) and only
builds when that fingerprint changed or the app is missing on a device.
"""
from __future__ import annotations

import asyncio
import shlex
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

from .device import ADB, AdbError, Device, run
from .fleet import gather_limited

DF_HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
STATE = DF_HOME / "devloop.json"
METRO_PORT = int(os.environ.get("INFINITEBUILD_METRO_PORT", 8081))

NATIVE_IGNORE = {"build", ".gradle", ".cxx", ".idea", "node_modules", ".externalNativeBuild", "intermediates"}


def _state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _save(st: dict) -> None:
    DF_HOME.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1))


# ------------------------------------------------------------- project ---
def detect(project: str | Path) -> dict:
    p = Path(project).expanduser().resolve()
    pkg = {}
    if (p / "package.json").exists():
        pkg = json.loads((p / "package.json").read_text())
    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    kind = "expo" if "expo" in deps else "react-native" if "react-native" in deps else \
        "android" if (p / "settings.gradle").exists() or (p / "settings.gradle.kts").exists() else "unknown"
    android_dir = p / "android" if (p / "android").exists() else (p if kind == "android" else None)
    app_id = None
    if android_dir:
        for f in ("app/build.gradle", "app/build.gradle.kts"):
            gf = android_dir / f
            if gf.exists():
                m = re.search(r'applicationId\s*=?\s*["\']([\w.]+)["\']', gf.read_text())
                if m:
                    app_id = m.group(1)
                    break
    if not app_id and (p / "app.json").exists():
        try:
            cfg = json.loads((p / "app.json").read_text())
            app_id = (cfg.get("expo", cfg).get("android") or {}).get("package")
        except ValueError:
            pass
    return {"root": str(p), "kind": kind, "android_dir": str(android_dir) if android_dir else None,
            "package": app_id, "has_metro": kind in ("expo", "react-native")}


def native_fingerprint(info: dict) -> str:
    """Hash of everything that changes the native app. JS/TS source is NOT included."""
    root = Path(info["root"])
    h = hashlib.sha256()
    files: list[Path] = []
    for name in ("package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb",
                 "app.json", "app.config.js", "app.config.ts", "eas.json"):
        if (root / name).exists():
            files.append(root / name)
    if info["android_dir"]:
        for dirpath, dirnames, filenames in os.walk(info["android_dir"]):
            dirnames[:] = [d for d in dirnames if d not in NATIVE_IGNORE]
            files += [Path(dirpath) / f for f in filenames]
    for f in sorted(files):
        rel = f.relative_to(root) if f.is_relative_to(root) else f
        if f.name in ("package.json",):
            # only dependency changes matter natively, not scripts/version bumps
            try:
                d = json.loads(f.read_text())
                data = json.dumps({k: d.get(k) for k in ("dependencies", "devDependencies")}, sort_keys=True).encode()
            except ValueError:
                data = f.read_bytes()
        else:
            data = f.read_bytes()
        h.update(str(rel).encode())
        h.update(hashlib.sha256(data).digest())
    return h.hexdigest()[:16]


# --------------------------------------------------------------- metro ---
def metro_running(port: int = METRO_PORT) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/status", timeout=2) as r:  # nosec B310 - local dev server
            return b"packager-status:running" in r.read()
    except OSError:
        return False


async def start_metro(info: dict, port: int = METRO_PORT, timeout: float = 120) -> str:
    if metro_running(port):
        return f"Metro already running on :{port}"
    cmd = os.environ.get("INFINITEBUILD_METRO_CMD")
    if cmd:
        args = cmd.split()
    elif info["kind"] == "expo":
        args = ["npx", "expo", "start", "--dev-client", "--port", str(port)]
    else:
        args = ["npx", "react-native", "start", "--port", str(port)]
    DF_HOME.mkdir(parents=True, exist_ok=True)
    log = open(DF_HOME / "metro.log", "ab")
    env = {**os.environ, "CI": "1", "BROWSER": "none"}  # no interactive prompts, no browser
    from .plat import detached
    args[0] = shutil.which(args[0]) or args[0]  # npx is npx.cmd on Windows
    proc = subprocess.Popen(args, cwd=info["root"], stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env=env, **detached())
    st = _state()
    st["metro_pid"] = proc.pid
    _save(st)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if metro_running(port):
            return f"Metro started on :{port} ({info['kind']})"
        if proc.poll() is not None:
            raise RuntimeError(f"Metro exited; see {DF_HOME / 'metro.log'}")
        await asyncio.sleep(1)
    raise RuntimeError(f"Metro didn't come up within {timeout:.0f}s; see {DF_HOME / 'metro.log'}")


def stop_metro() -> bool:
    pid = _state().get("metro_pid")
    if not pid:
        return False
    try:
        from .plat import kill, pid_alive
        if not pid_alive(pid):
            raise OSError("not running")
        kill(pid, tree=True)
        return True
    except OSError:
        return False


async def reverse_ports(devs: list, port: int = METRO_PORT) -> None:
    """Make localhost:8081 on each Android device reach Metro on this machine."""
    await gather_limited((d.adb("reverse", f"tcp:{port}", f"tcp:{port}", timeout=15)
                          for d in devs if not d.serial.startswith("web-")), 30)


async def reload_js(devs: list, port: int = METRO_PORT) -> str:
    """Reload the JS bundle everywhere. Asks Metro to broadcast a reload; if this
    Metro version has no /reload endpoint, sends the 'RR' shortcut to each device."""
    via = "metro"
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/reload", method="POST", data=b"")
        with urllib.request.urlopen(req, timeout=3) as r:  # nosec B310 - local Metro server
            ok = r.status < 400
    except OSError:
        ok = False
    if not ok:
        via = "keys"
        await gather_limited((d.shell("input text RR") for d in devs if not d.serial.startswith("web-")), 30)
    return via


# --------------------------------------------------------------- build ---
async def device_abi(devs: list) -> str:
    for d in devs:
        if not d.serial.startswith("web-"):
            abi = (await d.shell("getprop ro.product.cpu.abi", timeout=10)).strip()
            if abi:
                return abi
    import platform
    return "arm64-v8a" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"


GRADLE_TUNING = {
    "org.gradle.daemon": "true",
    "org.gradle.parallel": "true",
    "org.gradle.caching": "true",
    "org.gradle.configuration-cache": "true",
    "org.gradle.jvmargs": "-Xmx4g -XX:+UseParallelGC -Dfile.encoding=UTF-8",
    "kotlin.incremental": "true",
    "android.enableJetifier": None,  # left as the project has it
}


def optimize_gradle(info: dict) -> list[str]:
    """Add fast-build settings to android/gradle.properties (only ones not already set)."""
    if not info["android_dir"]:
        raise RuntimeError("no android/ folder (Expo: run `npx expo prebuild -p android` once, or use app_update)")
    gp = Path(info["android_dir"]) / "gradle.properties"
    text = gp.read_text() if gp.exists() else ""
    have = {l.split("=", 1)[0].strip() for l in text.splitlines() if "=" in l and not l.strip().startswith("#")}
    added = [f"{k}={v}" for k, v in GRADLE_TUNING.items() if v is not None and k not in have]
    if added:
        gp.write_text(text.rstrip("\n") + "\n\n# --- added by InfiniteBuild for fast incremental builds ---\n"
                      + "\n".join(added) + "\n")
    return added


_GRADLE_LAST: dict[str, float] = {}
_STOPPERS: dict[str, asyncio.Task] = {}
GRADLE_IDLE_STOP = 600  # seconds without a build before the Gradle (and Kotlin) daemons are stopped
GRADLE_IDLE_CHECK = 60


async def _stop_gradle_when_idle(ad: Path, gradlew: Path) -> None:
    """The daemons Gradle leaves behind hold ~1 GB or more for hours: stop them after 10 idle minutes."""
    while True:
        await asyncio.sleep(GRADLE_IDLE_CHECK)
        if time.monotonic() - _GRADLE_LAST.get(str(ad), 0) >= GRADLE_IDLE_STOP:
            proc = await asyncio.create_subprocess_exec(str(gradlew), "--stop", cwd=ad,
                                                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await proc.wait()
            _GRADLE_LAST.pop(str(ad), None)
            return


async def build_apk(info: dict, abi: str, log=print) -> tuple[str, float]:
    root = Path(info["root"])
    if not info["android_dir"] and info["kind"] == "expo":
        log("no android/ folder: running `npx expo prebuild -p android` once")
        await run("npx", "expo", "prebuild", "-p", "android", "--no-install", timeout=900)
        info.update(detect(root))
    if not info["android_dir"]:
        raise RuntimeError("can't find an Android project to build")
    ad = Path(info["android_dir"])
    from .plat import IS_WIN
    gradlew = ad / ("gradlew.bat" if IS_WIN else "gradlew")
    if not gradlew.exists():
        raise RuntimeError(f"{gradlew} not found")
    args = [str(gradlew), ":app:assembleDebug",
            f"-PreactNativeArchitectures={abi}",       # RN: build only the emulator's CPU
            "--build-cache", "--parallel", "--configuration-cache",
            "-Dorg.gradle.daemon.idletimeout=600000"]  # the Gradle daemon (~1 GB) quits after 10 idle minutes
    t0 = time.monotonic()

    async def gradle(a):
        proc = await asyncio.create_subprocess_exec(*a, cwd=ad, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT)
        out, _ = await proc.communicate()
        return proc.returncode, out.decode("utf-8", "replace")

    _GRADLE_LAST[str(ad)] = time.monotonic()
    code, text = await gradle(args)
    if code != 0 and "configuration cache" in text.lower():
        log("a Gradle plugin doesn't support the configuration cache; retrying without it")
        code, text = await gradle([a for a in args if a != "--configuration-cache"])
    _GRADLE_LAST[str(ad)] = time.monotonic()
    task = _STOPPERS.get(str(ad))
    if task is None or task.done():  # one watcher per project; a new one after it stopped the daemons
        _STOPPERS[str(ad)] = asyncio.create_task(_stop_gradle_when_idle(ad, gradlew))
    DF_HOME.mkdir(parents=True, exist_ok=True)
    (DF_HOME / "gradle.log").write_text(text)
    if code != 0:
        tail = "\n".join(text.splitlines()[-25:])
        raise RuntimeError(f"Gradle build failed:\n{tail}")
    apks = sorted((ad / "app/build/outputs/apk/debug").glob("*.apk"), key=lambda f: f.stat().st_mtime)
    if not apks:
        raise RuntimeError("build succeeded but no debug APK was found")
    abi_apk = [a for a in apks if abi in a.name]
    return str((abi_apk or apks)[-1]), round(time.monotonic() - t0, 1)


# ------------------------------------------------------------- install ---
def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


async def smart_install(apk: str, devs: list, package: str | None = None) -> dict:
    """Install only where needed: skip devices that already have this exact APK;
    otherwise delta-install (--fastdeploy) and fall back to a normal install."""
    digest = _sha(apk)
    st = _state()
    installed = st.setdefault("installed", {})
    results = {"skipped": [], "fastdeploy": [], "full": [], "failed": []}

    async def one(d: Device):
        key = f"{d.serial}|{package or Path(apk).name}"
        present = True
        if package:
            present = bool((await d.shell(f"pm path {shlex.quote(package)}", timeout=15)).strip())
        if present and installed.get(key) == digest:
            results["skipped"].append(d.serial)
            return
        try:
            await d.adb("install", "-r", "-t", "-g", "--fastdeploy", apk, timeout=600)
            results["fastdeploy"].append(d.serial)
        except AdbError:
            try:
                await d.adb("install", "-r", "-t", "-g", apk, timeout=600)
                results["full"].append(d.serial)
            except AdbError as e:
                results["failed"].append(f"{d.serial}: {e}")
                return
        installed[key] = digest

    await gather_limited((one(d) for d in devs if not d.serial.startswith("web-")), 20)
    _save(st)
    return results


# ------------------------------------------------------------ the loop ---
async def app_update(project: str, devs: list, force_build: bool = False, log=lambda m: None) -> dict:
    """One call after every code change. Decides JS reload vs native rebuild."""
    t0 = time.monotonic()
    info = detect(project)
    android = [d for d in devs if not d.serial.startswith("web-")]
    report: dict = {"project": info["root"], "kind": info["kind"], "package": info["package"]}
    if info["has_metro"]:
        report["metro"] = await start_metro(info)
        await reverse_ports(android)

    fp = native_fingerprint(info)
    st = _state()
    proj = st.setdefault("projects", {}).setdefault(info["root"], {})
    missing = []
    if info["package"]:
        checks = await gather_limited((d.shell(f"pm path {shlex.quote(info['package'])}", timeout=15) for d in android), 30)
        missing = [d.serial for d, c in zip(android, checks) if isinstance(c, BaseException) or not c.strip()]
    need_build = force_build or proj.get("native_fp") != fp or not proj.get("apk") \
        or not Path(proj.get("apk", "")).exists()
    report["native_changed"] = proj.get("native_fp") != fp

    if need_build or missing:
        if need_build:
            abi = await device_abi(android)
            apk, secs = await build_apk(info, abi, log)
            proj.update(native_fp=fp, apk=apk, abi=abi)
            _save(st)
            report["build"] = {"apk": apk, "abi": abi, "seconds": secs}
        report["install"] = await smart_install(proj["apk"], android, info["package"])
        if info["package"]:
            await gather_limited((d.launch(info["package"]) for d in android), 30)
        report["action"] = "rebuilt + installed" if need_build else "installed on devices that were missing the app"
    else:
        report["action"] = "JS reload only (no native changes, no build, no install)"
        if info["has_metro"]:
            report["reload_via"] = await reload_js(android)
    report["seconds"] = round(time.monotonic() - t0, 1)
    return report
