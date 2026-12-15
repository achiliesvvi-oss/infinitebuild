"""iOS simulators (macOS + Xcode).

* `xcrun simctl` creates, boots, installs, launches, screenshots, sets location,
  sends push notifications and switches dark mode, all built into Xcode.
* `idb` (Meta's iOS Development Bridge) adds what simctl can't: taps, swipes,
  typing, hardware buttons, the accessibility tree and a live H.264 stream.
  Install: `brew install facebook/fb/idb-companion` and `pip install fb-idb`.

Coordinates: everything outside this file uses SCREEN PIXELS, exactly like Android,
so screenshots, the dashboard and Claude's taps line up. idb works in points, so
IOSDevice converts using the device's scale (2x / 3x).
Serials look like `ios-<UDID>`.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from .device import AdbError, Device, Element, run

XCRUN = os.environ.get("INFINITEBUILD_XCRUN", "xcrun")
def _idb_bin() -> str:
    """idb lives in its own virtualenv (like mitmproxy) so its pinned libraries can't clash."""
    for c in (os.environ.get("INFINITEBUILD_IDB"), shutil.which("idb"),
              str(Path.home() / ".infinitebuild-idb" / "bin" / "idb")):
        if c and os.path.exists(c):
            return c
    return "idb"


IDB = _idb_bin()
PREFIX = "ios-"
NAME_TAG = "InfiniteBuild"

# HID usage codes for idb `ui key`
HID = {"ENTER": 40, "ESCAPE": 41, "DEL": 42, "BACKSPACE": 42, "TAB": 43, "SPACE": 44,
       "FORWARD_DEL": 76, "RIGHT": 79, "LEFT": 80, "DOWN": 81, "UP": 82,
       "MOVE_HOME": 74, "MOVE_END": 77, "PAGE_UP": 75, "PAGE_DOWN": 78}

# device-type families, most preferred pattern first; newest model wins within a pattern
IOS_PROFILES = {
    "iphone":          ("iPhone",       [r"^iPhone \d+$"]),
    "iphone-pro":      ("iPhone Pro",   [r"^iPhone \d+ Pro$"]),
    "iphone-pro-max":  ("iPhone Pro Max", [r"^iPhone \d+ Pro Max$"]),
    "iphone-se":       ("iPhone SE",    [r"^iPhone SE"]),
    "ipad":            ("iPad",         [r"^iPad \(\w+ generation\)$", r"^iPad \(A\d+\)$", r"^iPad$"]),
    "ipad-pro":        ("iPad Pro",     [r"^iPad Pro 13", r"^iPad Pro \(12\.9"]),
    "ipad-mini":       ("iPad mini",    [r"^iPad mini"]),
}


def available() -> bool:
    return bool(shutil.which(XCRUN) or os.path.exists(XCRUN))


async def simctl(*args: str, timeout: float = 120, check: bool = True) -> str:
    return (await run(XCRUN, "simctl", *args, timeout=timeout, check=check)).decode("utf-8", "replace")


async def list_devices() -> list[dict]:
    if not available():
        return []
    try:
        data = json.loads(await simctl("list", "devices", "-j", timeout=30))
    except (AdbError, ValueError, OSError):
        return []
    out = []
    for runtime, devs in data.get("devices", {}).items():
        if "iOS" not in runtime:
            continue
        ver = runtime.rsplit("iOS-", 1)[-1].replace("-", ".")
        for d in devs:
            if d.get("isAvailable", True):
                out.append({**d, "os": f"iOS {ver}", "runtime": runtime})
    return out


async def booted_serials() -> list[str]:
    return [PREFIX + d["udid"] for d in await list_devices() if d.get("state") == "Booted"]


def _profile_from_name(name: str) -> str:
    m = re.search(rf"{NAME_TAG} ([\w-]+) #\d+", name)
    return m.group(1) if m else "ios"


class IOSDevice(Device):
    """Same interface as the Android Device; unsupported operations raise AdbError."""

    def __init__(self, serial: str):
        super().__init__(serial)
        self.udid = serial.removeprefix(PREFIX)
        self._scale: float | None = None

    def __repr__(self) -> str:
        return f"IOSDevice({self.udid})"

    async def idb(self, *args: str, timeout: float = 60) -> str:
        if not (shutil.which(IDB) or os.path.exists(IDB)):
            raise AdbError("idb is not installed: brew install facebook/fb/idb-companion && pip install fb-idb")
        return (await run(IDB, *args, "--udid", self.udid, timeout=timeout)).decode("utf-8", "replace")

    # ---- state ------------------------------------------------------------
    async def _record(self) -> dict:
        for d in await list_devices():
            if d["udid"] == self.udid:
                return d
        raise AdbError(f"simulator {self.udid} not found")

    async def booted(self) -> bool:
        try:
            return (await self._record()).get("state") == "Booted"
        except AdbError:
            return False

    async def wait_booted(self, timeout: float = 300) -> None:
        await simctl("bootstatus", self.udid, "-b", timeout=timeout)

    async def info(self) -> dict:
        r = await self._record()
        return {"serial": self.serial, "model": r.get("name", "iOS"), "android": r["os"], "os": r["os"],
                "booted": r.get("state") == "Booted", "profile": _profile_from_name(r.get("name", ""))}

    async def _dims(self) -> None:
        if self._scale and self._size:
            return
        try:
            d = json.loads(await self.idb("describe", "--json", timeout=20))
            sd = d.get("screen_dimensions") or {}
            w, h = int(sd["width"]), int(sd["height"])
            self._scale = w / float(sd.get("width_points") or w)
            self._size = (w, h)
            return
        except (AdbError, ValueError, KeyError):
            pass
        img = await self.frame()  # fallback: pixels from a screenshot, assume 3x on phones / 2x on iPads
        self._size = img.size
        self._scale = 2.0 if min(img.size) >= 1500 else 3.0

    async def size(self) -> tuple[int, int]:
        await self._dims()
        return self._size  # type: ignore[return-value]

    async def _pts(self, x: float, y: float) -> tuple[str, str]:
        await self._dims()
        s = self._scale or 1.0
        return str(round(x / s)), str(round(y / s))

    # ---- screen -----------------------------------------------------------
    async def screenshot(self) -> bytes:
        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            await simctl("io", self.udid, "screenshot", "--type=png", path, timeout=30)
            data = Path(path).read_bytes()
        finally:
            os.unlink(path)
        if not data.startswith(b"\x89PNG"):
            raise AdbError(f"screenshot failed on {self.serial}")
        return data

    async def frame(self):
        import io
        from PIL import Image
        img = Image.open(io.BytesIO(await self.screenshot()))
        img.load()
        return img

    # ---- input (pixels in, points to idb) ----------------------------------
    async def tap(self, x: float, y: float) -> None:
        await self.idb("ui", "tap", *await self._pts(x, y))

    async def long_press(self, x: float, y: float, ms: int = 800) -> None:
        await self.idb("ui", "tap", *await self._pts(x, y), "--duration", f"{ms / 1000:.2f}")

    async def swipe(self, x1, y1, x2, y2, ms: int = 300) -> None:
        await self.idb("ui", "swipe", *await self._pts(x1, y1), *await self._pts(x2, y2),
                       "--duration", f"{ms / 1000:.2f}")

    async def type_text(self, text: str) -> None:
        await self.idb("ui", "text", text)

    async def key(self, key) -> None:
        k = str(key).upper().removeprefix("KEYCODE_")
        if k == "HOME":
            await self.idb("ui", "button", "HOME")
        elif k in ("POWER", "LOCK", "SLEEP"):
            await self.idb("ui", "button", "LOCK")
        elif k == "BACK":  # iOS has no back button: the system back gesture is a swipe from the left edge
            w, h = await self.size()
            await self.swipe(4, h * 0.5, w * 0.7, h * 0.5, 250)
        elif k == "SETTINGS":
            await self.launch("com.apple.Preferences")
        elif k == "APP_SWITCH":
            w, h = await self.size()  # swipe up from the bottom edge and pause
            await self.swipe(w * 0.5, h - 4, w * 0.5, h * 0.6, 600)
        elif k in HID:
            await self.idb("ui", "key", str(HID[k]))
        elif str(key).isdigit():
            await self.idb("ui", "key", str(key))
        else:
            raise AdbError(f"key '{key}' has no iOS equivalent")

    # ---- UI tree ----------------------------------------------------------
    async def ui_elements(self) -> list[Element]:
        await self._dims()
        s = self._scale or 1.0
        raw = await self.idb("ui", "describe-all", "--json", timeout=30)
        try:
            items = json.loads(raw)
        except ValueError:
            items = [json.loads(l) for l in raw.splitlines() if l.strip().startswith("{")]
        out = []
        tappable = ("Button", "Link", "Cell", "TextField", "SecureTextField", "SearchField", "Switch",
                    "Tab", "Slider", "Stepper", "SegmentedControl", "MenuItem", "Image")
        for it in items:
            f = it.get("frame") or {}
            x, y = float(f.get("x", 0)) * s, float(f.get("y", 0)) * s
            w, h = float(f.get("width", 0)) * s, float(f.get("height", 0)) * s
            if w <= 0 or h <= 0:
                continue
            kind = str(it.get("type") or it.get("role") or "").replace("AX", "")
            label = str(it.get("AXLabel") or "")
            value = str(it.get("AXValue") or "")
            out.append(Element(text=label or value, desc=label, rid=str(it.get("AXUniqueId") or ""),
                               cls=kind, clickable=any(t in kind for t in tappable) and it.get("enabled", True),
                               bounds=(int(x), int(y), int(x + w), int(y + h))))
        return out

    # ---- apps -------------------------------------------------------------
    async def install(self, path: str) -> None:
        p = Path(path)
        if p.suffix.lower() == ".apk":
            raise AdbError("that's an Android APK; iOS needs a simulator .app (or a .zip / .ipa of one)")
        target = p
        tmp = None
        if p.suffix.lower() in (".zip", ".ipa"):
            import zipfile
            tmp = Path(tempfile.mkdtemp(prefix="df-ios-"))
            with zipfile.ZipFile(p) as z:
                z.extractall(tmp)
            apps = list(tmp.rglob("*.app"))
            if not apps:
                raise AdbError("no .app bundle inside that archive (simulator builds only)")
            target = apps[0]
        try:
            await simctl("install", self.udid, str(target), timeout=600)
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)

    async def launch(self, bundle_or_url: str) -> None:
        if "://" in bundle_or_url:
            await simctl("openurl", self.udid, bundle_or_url)
        else:
            await simctl("launch", self.udid, bundle_or_url)

    async def stop_app(self, bundle: str) -> None:
        await simctl("terminate", self.udid, bundle, check=False)

    async def clear_app(self, bundle: str) -> None:
        """Delete the app's data (documents, caches, preferences); the app stays installed."""
        await self.stop_app(bundle)
        path = (await simctl("get_app_container", self.udid, bundle, "data", check=False)).strip()
        if path and Path(path).is_dir() and "CoreSimulator" in path:  # only ever inside a simulator's data
            for sub in ("Documents", "Library", "tmp"):
                d = Path(path) / sub
                if d.exists():
                    shutil.rmtree(d, ignore_errors=True)
                    d.mkdir(exist_ok=True)

    async def shell(self, cmd: str, timeout: float = 60.0) -> str:
        """Runs a command in the simulator's environment. Its processes run on this Mac, as you, and can
        read your files, so policy treats this as a host command too."""
        from .policy import load
        if "host" in load()["deny"]:
            raise PermissionError("an iOS simulator shell runs on this computer; host commands are turned off by policy")
        return await simctl("spawn", self.udid, "sh", "-c", cmd, timeout=timeout)

    # ---- logs & crashes ---------------------------------------------------
    # "since when" is stored on disk, so every process (CLI, dashboard, Claude) agrees
    _SINCE = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild")) / "ios_logs.json"

    @property
    def _log_since(self) -> float:
        try:
            return float(json.loads(self._SINCE.read_text()).get(self.udid, 0))
        except (OSError, ValueError):
            return 0.0

    async def clear_logs(self) -> None:
        try:
            data = json.loads(self._SINCE.read_text())
        except (OSError, ValueError):
            data = {}
        data[self.udid] = time.time() - 1
        self._SINCE.parent.mkdir(parents=True, exist_ok=True)
        self._SINCE.write_text(json.dumps(data))

    async def logs(self, package: str | None = None, lines: int = 200, level: str = "V") -> str:
        mins = max(1, int((time.time() - (self._log_since or time.time() - 600)) / 60) + 1)
        pred = []
        if package:
            pred = ["--predicate", f'subsystem CONTAINS "{package}" OR process CONTAINS "{package.split(".")[-1]}"']
        out = await simctl("spawn", self.udid, "log", "show", "--last", f"{min(mins, 60)}m",
                           "--style", "compact", *pred, timeout=60, check=False)
        return "\n".join(out.splitlines()[-lines:])

    async def crashes(self, package: str | None = None) -> list[str]:
        reports = Path(os.environ.get("INFINITEBUILD_IOS_CRASH_DIR", Path.home() / "Library/Logs/DiagnosticReports"))
        found = []
        if not reports.exists():
            return found
        for f in sorted(reports.glob("*.ips"), key=lambda x: x.stat().st_mtime):
            if f.stat().st_mtime < self._log_since:
                continue
            text = f.read_text(errors="replace")
            if self.udid not in text and "Simulator" not in text:
                continue
            short = package.split(".")[-1].lower() if package else ""
            if package and package not in text and short not in f.name.lower() and f'"{short}' not in text.lower():
                continue
            m = re.search(r'"exception"\s*:\s*\{[^}]*"type"\s*:\s*"([^"]+)"[^}]*?(?:"signal"\s*:\s*"([^"]+)")?', text)
            head = f"CRASH {f.name}: " + (" ".join(x for x in (m.groups() if m else ()) if x) or "see report")
            found.append(head + "\n" + text[:2500])
        return found

    async def notifications(self, package: str | None = None) -> list[dict]:
        raise AdbError("iOS simulators don't expose posted notifications; use push() and check the screen")

    # ---- device setup -----------------------------------------------------
    async def set_location(self, lat: float, lng: float) -> None:
        await simctl("location", self.udid, "set", f"{lat},{lng}")

    async def set_screen(self, width=None, height=None, dpi=None) -> None:
        raise AdbError("iOS simulators have a fixed screen; start the model you need (e.g. ios-ipad)")

    async def set_locale(self, locale: str) -> None:
        raise AdbError("iOS language is set per simulator in Settings > General > Language & Region")

    async def scan(self, code: str, mode: str = "keyboard") -> None:
        await self.type_text(code)
        await self.key("ENTER")

    async def set_network(self, online: bool) -> None:
        raise AdbError("iOS simulators share the Mac's network; use network_conditions or api_mock to simulate outages")

    async def set_appearance(self, dark: bool) -> None:
        await simctl("ui", self.udid, "appearance", "dark" if dark else "light")

    async def push(self, bundle: str, title: str, body: str, data: dict | None = None) -> None:
        """Deliver a push notification directly (no APNs, no certificates)."""
        payload = {"aps": {"alert": {"title": title, "body": body}, "sound": "default"}, **(data or {})}
        fd, path = tempfile.mkstemp(suffix=".apns")
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f)
        try:
            await simctl("push", self.udid, bundle, path)
        finally:
            os.unlink(path)

    async def record(self, seconds: int, local_path: str) -> str:
        proc = await asyncio.create_subprocess_exec(XCRUN, "simctl", "io", self.udid, "recordVideo",
                                                    "--codec=h264", "--force", local_path)
        await asyncio.sleep(min(seconds, 180))
        proc.send_signal(2)  # Ctrl+C finalises the file
        await proc.wait()
        return local_path

    async def enable_dev_mode(self) -> None:
        return None  # simulators are always "developer" devices

    async def perf(self, package: str, measure_start: bool = True) -> dict:
        raise AdbError("performance stats are Android-only for now (iOS: use Instruments)")


class IOSBackend:
    name = "ios"

    async def _devicetypes(self) -> list[dict]:
        return json.loads(await simctl("list", "devicetypes", "-j")).get("devicetypes", [])

    async def _runtime(self) -> dict:
        rts = [r for r in json.loads(await simctl("list", "runtimes", "-j")).get("runtimes", [])
               if r.get("isAvailable", True) and "iOS" in r.get("name", "")]
        if not rts:
            raise AdbError("no iOS simulator runtime installed: open Xcode > Settings > Components and add iOS")
        return max(rts, key=lambda r: [int(x) for x in re.findall(r"\d+", r.get("version", "0"))])

    async def resolve_type(self, profile: str) -> dict:
        if profile not in IOS_PROFILES:
            raise AdbError(f"unknown iOS profile '{profile}': {', '.join(IOS_PROFILES)}")
        types = await self._devicetypes()
        for pattern in IOS_PROFILES[profile][1]:
            hits = [t for t in types if re.search(pattern, t["name"])]
            if hits:
                def ver(t):
                    nums = re.findall(r"\d+", t["name"])
                    return [int(n) for n in nums] or [0]
                return max(hits, key=ver)
        raise AdbError(f"this Xcode has no simulator model for '{profile}'")

    async def up(self, count: int, start_index: int = -1, profile: str = "iphone", image=None, parallel: int = 3) -> list:
        if not available():
            raise AdbError("Xcode is not installed (iOS simulators need it: Mac App Store > Xcode)")
        dtype = await self.resolve_type(profile)
        runtime = await self._runtime()
        existing = [d["name"] for d in await list_devices()]
        n = sum(1 for e in existing if e.startswith(f"{NAME_TAG} {profile} #"))
        sem = asyncio.Semaphore(parallel)

        async def one(k: int):
            async with sem:
                name = f"{NAME_TAG} {profile} #{n + k + 1}"
                udid = (await simctl("create", name, dtype["identifier"], runtime["identifier"])).strip()
                await simctl("boot", udid, check=False)
                dev = IOSDevice(PREFIX + udid)
                await dev.wait_booted(600)
                return dev.serial

        return await asyncio.gather(*(one(k) for k in range(count)), return_exceptions=True)

    async def down(self) -> int:
        mine = [d for d in await list_devices() if d["name"].startswith(NAME_TAG + " ")]
        for d in mine:
            await simctl("shutdown", d["udid"], check=False)
            await simctl("delete", d["udid"], check=False)
        return len(mine)
