"""Control of a single Android device/emulator over adb."""
from __future__ import annotations

import asyncio
import os
import re
import shlex
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass

ADB = os.environ.get("INFINITEBUILD_ADB", "adb")


class AdbError(RuntimeError):
    pass


_RAW_SUPPORT: dict[str, bool] = {}


def _parse_raw(data: bytes):
    """`screencap` without -p: header (w, h, format[, colorspace]) + RGBA pixels."""
    import struct
    from PIL import Image

    if len(data) < 16:
        return None
    w, h, fmt = struct.unpack_from("<III", data, 0)
    if not (0 < w < 10000 and 0 < h < 10000) or fmt not in (1, 2, 5):  # RGBA_8888, RGBX_8888, BGRA_8888
        return None
    px = w * h * 4
    for header in (16, 12):  # Android 9+ adds a colorspace field
        if len(data) - header == px:
            mode = "BGRA" if fmt == 5 else "RGBA"
            img = Image.frombuffer("RGBA", (w, h), data[header:], "raw", mode, 0, 1)
            return img
    return None


async def run(*args: str, timeout: float = 60.0, check: bool = True) -> bytes:
    from .plat import cmd_for
    proc = await asyncio.create_subprocess_exec(
        *cmd_for(args[0]), *args[1:], stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise AdbError(f"timeout after {timeout:.0f}s: {' '.join(args)}")
    if check and proc.returncode != 0:
        msg = (err or out).decode("utf-8", "replace").strip()
        raise AdbError(msg or f"exit code {proc.returncode}: {' '.join(args)}")
    return out


KEYCODES = {
    "HOME": 3, "BACK": 4, "CALL": 5, "ENDCALL": 6, "UP": 19, "DOWN": 20, "LEFT": 21,
    "RIGHT": 22, "CENTER": 23, "VOLUME_UP": 24, "VOLUME_DOWN": 25, "POWER": 26,
    "CAMERA": 27, "TAB": 61, "SPACE": 62, "ENTER": 66, "DEL": 67, "BACKSPACE": 67,
    "MENU": 82, "SEARCH": 84, "ESCAPE": 111, "FORWARD_DEL": 112, "APP_SWITCH": 187,
    "WAKEUP": 224, "SLEEP": 223,
}

_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


@dataclass
class Element:
    text: str
    desc: str
    rid: str
    cls: str
    clickable: bool
    bounds: tuple[int, int, int, int]

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return (x1 + x2) // 2, (y1 + y2) // 2

    def short(self) -> str:
        label = self.text or self.desc or self.rid.split("/")[-1] or self.cls.split(".")[-1]
        cx, cy = self.center
        flag = "*" if self.clickable else " "
        rid = f" id={self.rid}" if self.rid else ""
        return f"{flag} ({cx},{cy}) {self.cls.split('.')[-1]} \"{label}\"{rid}"


class Device:
    def __init__(self, serial: str):
        self.serial = serial
        self._size: tuple[int, int] | None = None

    def __repr__(self) -> str:
        return f"Device({self.serial})"

    # ---- raw access -------------------------------------------------------
    passive = False   # set on devices only being looked at (print watcher, thumbnails): not "use"

    async def adb(self, *args: str, timeout: float = 60.0) -> bytes:
        if not self.passive:
            from .resources import touch
            touch(self.serial)  # in use: the idle pauser leaves it alone
        return await run(ADB, "-s", self.serial, *args, timeout=timeout)

    async def shell(self, cmd: str, timeout: float = 60.0) -> str:
        return (await self.adb("shell", cmd, timeout=timeout)).decode("utf-8", "replace")

    # ---- state ------------------------------------------------------------
    async def booted(self) -> bool:
        try:
            return (await self.shell("getprop sys.boot_completed", timeout=10)).strip() == "1"
        except AdbError:
            return False

    async def wait_booted(self, timeout: float = 300) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if await self.booted():
                return
            await asyncio.sleep(2)
        raise AdbError(f"{self.serial} did not finish booting in {timeout:.0f}s")

    async def size(self) -> tuple[int, int]:
        if self._size is None:
            out = await self.shell("wm size", timeout=10)
            found = re.findall(r"(\d+)x(\d+)", out)
            if not found:
                raise AdbError(f"could not read screen size: {out!r}")
            w, h = found[-1]  # Override size (if any) is listed last
            self._size = (int(w), int(h))
        return self._size

    async def info(self) -> dict:
        props = await self.shell(
            "getprop ro.product.model; getprop ro.build.version.release; getprop sys.boot_completed",
            timeout=10,
        )
        model, release, boot = (props.splitlines() + ["", "", ""])[:3]
        return {
            "serial": self.serial,
            "model": model.strip(),
            "android": release.strip(),
            "booted": boot.strip() == "1",
        }

    # ---- screen -----------------------------------------------------------
    async def frame(self):
        """The screen as a PIL image. Pulls RAW pixels (no PNG compression on the
        device, which is the slow part); encoding then happens on the host with
        SIMD-accelerated libjpeg-turbo / zlib. Falls back to PNG if raw fails."""
        from PIL import Image
        import io as _io

        if _RAW_SUPPORT.get(self.serial, True):
            try:
                data = await self.adb("exec-out", "screencap", timeout=30)
                img = _parse_raw(data)
                if img is not None:
                    _RAW_SUPPORT[self.serial] = True
                    return img
            except AdbError:
                pass
            _RAW_SUPPORT[self.serial] = False
        data = await self.adb("exec-out", "screencap", "-p", timeout=30)
        if not data.startswith(b"\x89PNG"):
            raise AdbError(f"screencap returned no image on {self.serial}")
        return Image.open(_io.BytesIO(data))

    async def screenshot(self) -> bytes:
        """PNG bytes (fast compression), built from a raw frame."""
        import io as _io
        buf = _io.BytesIO()
        (await self.frame()).convert("RGB").save(buf, "PNG", compress_level=1)
        return buf.getvalue()

    async def screenshot_jpeg(self, max_side: int = 900, quality: int = 72) -> tuple[bytes, float]:
        from .imaging import to_jpeg
        return to_jpeg(await self.frame(), max_side, quality)

    # ---- input ------------------------------------------------------------
    async def tap(self, x: float, y: float) -> None:
        await self.shell(f"input tap {int(x)} {int(y)}")

    async def swipe(self, x1: float, y1: float, x2: float, y2: float, ms: int = 300) -> None:
        await self.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(ms)}")

    async def long_press(self, x: float, y: float, ms: int = 800) -> None:
        await self.swipe(x, y, x, y, ms)

    async def type_text(self, text: str) -> None:
        # `input text` treats %s as a space and chokes on raw spaces.
        safe = text.replace("%", r"\%").replace(" ", "%s")
        for i in range(0, len(safe), 200):
            await self.shell("input text " + shlex.quote(safe[i : i + 200]))

    async def key(self, key: str | int) -> None:
        code = KEYCODES.get(str(key).upper().removeprefix("KEYCODE_"), key)
        if not re.fullmatch(r"(KEYCODE_)?[A-Za-z0-9_]{1,40}", str(code)):
            raise ValueError(f"not a valid key: {key!r}")
        await self.shell(f"input keyevent {shlex.quote(str(code))}")

    # ---- UI tree ----------------------------------------------------------
    async def ui_elements(self) -> list[Element]:
        raw = await self.shell(
            "uiautomator dump /sdcard/.df_ui.xml >/dev/null 2>&1; cat /sdcard/.df_ui.xml",
            timeout=30,
        )
        start = raw.find("<hierarchy")
        end = raw.rfind("</hierarchy>")
        if start < 0 or end < 0:
            raise AdbError("UI dump failed (screen may be animating or secure)")
        xml = raw[start : end + len("</hierarchy>")]
        if "<!ENTITY" in raw or "<!DOCTYPE" in raw:  # uiautomator never writes these: refuse entity tricks
            raise AdbError("UI dump contained XML entity declarations; refused")
        try:
            root = ET.fromstring(xml)  # nosec B314 - no DTD/entities allowed (checked above)
        except ET.ParseError as e:
            raise AdbError(f"UI dump wasn't valid XML: {e}") from None
        elements = []
        for node in root.iter("node"):
            m = _BOUNDS.match(node.get("bounds", ""))
            if not m:
                continue
            b = tuple(int(v) for v in m.groups())
            if b[2] <= b[0] or b[3] <= b[1]:
                continue
            elements.append(
                Element(
                    text=node.get("text", ""),
                    desc=node.get("content-desc", ""),
                    rid=node.get("resource-id", ""),
                    cls=node.get("class", ""),
                    clickable=node.get("clickable") == "true",
                    bounds=b,  # type: ignore[arg-type]
                )
            )
        return elements

    async def find(
        self, text: str | None = None, id: str | None = None, desc: str | None = None,
        exact: bool = False,
    ) -> list[Element]:
        def match(value: str, want: str) -> bool:
            return value == want if exact else want.lower() in value.lower()

        hits = []
        for el in await self.ui_elements():
            if text is not None and not (match(el.text, text) or match(el.desc, text)):
                continue
            if desc is not None and not match(el.desc, desc):
                continue
            if id is not None and not (el.rid == id or el.rid.endswith("/" + id)):
                continue
            hits.append(el)
        # exact text matches first, then clickable, then smallest area
        hits.sort(key=lambda e: (
            0 if text and (e.text == text or e.desc == text) else 1,
            0 if e.clickable else 1,
            (e.bounds[2] - e.bounds[0]) * (e.bounds[3] - e.bounds[1]),
        ))
        return hits

    async def tap_element(self, **query) -> Element:
        hits = await self.find(**query)
        if not hits:
            raise AdbError(f"no element matching {query}")
        await self.tap(*hits[0].center)
        return hits[0]

    async def wait_for(self, timeout: float = 15, **query) -> Element:
        deadline = time.monotonic() + timeout
        last_err = ""
        while time.monotonic() < deadline:
            try:
                hits = await self.find(**query)
                if hits:
                    return hits[0]
            except AdbError as e:
                last_err = str(e)
            await asyncio.sleep(0.7)
        raise AdbError(f"timed out after {timeout:.0f}s waiting for {query} {last_err}".strip())

    # ---- apps -------------------------------------------------------------
    async def install(self, apk: str) -> None:
        await self.adb("install", "-r", "-g", apk, timeout=600)

    async def launch(self, package: str) -> None:
        out = await self.shell(
            f"monkey -p {shlex.quote(package)} -c android.intent.category.LAUNCHER 1"
        )
        if "No activities found" in out:
            raise AdbError(f"{package} is not installed or has no launcher activity")

    async def stop_app(self, package: str) -> None:
        await self.shell(f"am force-stop {shlex.quote(package)}")

    async def clear_app(self, package: str) -> None:
        await self.shell(f"pm clear {shlex.quote(package)}")

    # ---- developer mode ---------------------------------------------------
    DEV_MODE = (
        "settings put global development_settings_enabled 1; "
        "settings put global adb_enabled 1; "
        "settings put global stay_on_while_plugged_in 7; "        # never sleep
        "settings put global verifier_verify_adb_installs 0; "    # no install verification prompts
        "settings put global package_verifier_enable 0; "
        "settings put secure anr_show_background 1; "              # show ANR dialogs for background apps
        "settings put global window_animation_scale 0; "
        "settings put global transition_animation_scale 0; "
        "settings put global animator_duration_scale 0; "
        "setprop persist.logd.size 16777216; "                      # 16 MB log buffers: crashes aren't lost
        "svc power stayon true"
    )
    DEBUG_TOGGLES = {
        # name: (on command, off command)
        "show_touches": ("settings put system show_touches 1", "settings put system show_touches 0"),
        "pointer_location": ("settings put system pointer_location 1", "settings put system pointer_location 0"),
        "layout_bounds": ("setprop debug.layout true; service call activity 1599295570",
                          "setprop debug.layout false; service call activity 1599295570"),
        "gpu_bars": ("setprop debug.hwui.profile visual_bars; service call activity 1599295570",
                     "setprop debug.hwui.profile false; service call activity 1599295570"),
        "overdraw": ("setprop debug.hwui.overdraw show; service call activity 1599295570",
                     "setprop debug.hwui.overdraw false; service call activity 1599295570"),
        "strict_mode_flash": ("setprop persist.sys.strictmode.visual 1", "setprop persist.sys.strictmode.visual 0"),
        "dont_keep_activities": ("settings put global always_finish_activities 1",
                                 "settings put global always_finish_activities 0"),
    }

    async def enable_dev_mode(self) -> None:
        from .realdev import guard
        await guard(self, "changing developer settings")
        """Developer options on, debugging on, no sleep, bigger log buffers, no animations."""
        await self.shell(self.DEV_MODE, timeout=30)

    async def debug_toggle(self, name: str, on: bool = True) -> None:
        from .realdev import guard
        await guard(self, "changing a developer switch")
        if name not in self.DEBUG_TOGGLES:
            raise ValueError(f"unknown toggle '{name}': {', '.join(self.DEBUG_TOGGLES)}")
        await self.shell(self.DEBUG_TOGGLES[name][0 if on else 1])

    async def debug_app(self, package: str, wait_for_debugger: bool = False, clear: bool = False) -> None:
        """Mark an app as the debug app (optionally pause it at start until a debugger attaches)."""
        if clear:
            await self.shell("am clear-debug-app")
        else:
            await self.shell(f"am set-debug-app {'-w ' if wait_for_debugger else ''}--persistent {shlex.quote(package)}")

    # ---- logs, crashes ----------------------------------------------------
    async def clear_logs(self) -> None:
        await self.shell("logcat -b all -c", timeout=15)

    async def crashes(self, package: str | None = None) -> list[str]:
        """Java/native crashes and ANRs since the last clear_logs()."""
        out = await self.shell(
            "logcat -d -b crash -v brief; logcat -d -b main,system -v brief -s ActivityManager:E",
            timeout=30,
        )
        blocks: list[list[str]] = []
        for line in out.splitlines():
            starts = ("FATAL EXCEPTION" in line or "*** *** ***" in line
                      or "ANR in" in line)
            if starts:
                blocks.append([line])
            elif blocks and len(blocks[-1]) < 40 and (line.startswith("E/") or line.startswith("F/")):
                blocks[-1].append(line)
        text = ["\n".join(b) for b in blocks]
        if package:
            text = [t for t in text if package in t]
        return text

    async def logs(self, package: str | None = None, lines: int = 200, level: str = "V") -> str:
        pid = ""
        if package:
            pid = (await self.shell(f"pidof {shlex.quote(package)}", timeout=10)).strip().split(" ")[0]
            if not pid:
                return f"{package} is not running"
        words = {"VERBOSE": "V", "DEBUG": "D", "INFO": "I", "WARN": "W", "WARNING": "W", "ERROR": "E",
                 "FATAL": "F", "SILENT": "S"}
        level = str(level or "V").strip().upper()
        level = words.get(level, level)
        if level not in ("V", "D", "I", "W", "E", "F", "S"):
            raise ValueError(f"log level must be one of V D I W E F S, not {level!r}")
        cmd = f"logcat -d -v time -t {int(lines)} '*:{level}'" + (f" --pid={pid}" if pid else "")
        return await self.shell(cmd, timeout=30)

    async def set_location(self, lat: float, lng: float) -> None:
        if self.serial.startswith("emulator-"):
            await self.adb("emu", "geo", "fix", str(lng), str(lat), timeout=15)
            return
        await self.shell(
            "cmd location set-location-enabled true; "
            "cmd location providers add-test-provider gps 2>/dev/null; "
            "cmd location providers set-test-provider-enabled gps true; "
            f"cmd location providers set-test-provider-location gps --location {lat},{lng}",
            timeout=15,
        )

    async def scan(self, code: str, mode: str = "keyboard") -> None:
        """Simulate a barcode / QR scan.
        keyboard: like a USB/Bluetooth scanner (types the code, then Enter); most POS apps listen this way.
        sunmi:    Sunmi handheld scanner broadcast (com.sunmi.scanner.ACTION_DATA_CODE_RECEIVED).
        other:    any broadcast action, e.g. mode="broadcast:com.symbol.datawedge.api.RESULT_ACTION|com.symbol.datawedge.data_string"."""
        if mode == "keyboard":
            await self.type_text(code)
            await self.key("ENTER")
        elif mode == "sunmi":
            await self.shell("am broadcast -a com.sunmi.scanner.ACTION_DATA_CODE_RECEIVED "
                             f"--es data {shlex.quote(code)} --es source_byte {shlex.quote(code)}")
        elif mode.startswith("broadcast:"):
            action, _, extra = mode.removeprefix("broadcast:").partition("|")
            await self.shell(f"am broadcast -a {shlex.quote(action)} --es {shlex.quote(extra or 'data')} {shlex.quote(code)}")
        else:
            raise AdbError(f"unknown scan mode '{mode}' (keyboard, sunmi, broadcast:<action>|<extra>)")

    async def set_network(self, online: bool) -> None:
        from .realdev import guard
        await guard(self, "changing airplane mode")
        """Real network cut: airplane mode on/off (works without the capture proxy)."""
        await self.shell(f"cmd connectivity airplane-mode {'disable' if online else 'enable'}")

    async def set_appearance(self, dark: bool) -> None:
        from .realdev import guard
        await guard(self, "changing dark mode")
        await self.shell(f"cmd uimode night {'yes' if dark else 'no'}")

    async def set_locale(self, locale: str) -> None:
        from .realdev import guard
        await guard(self, "changing the device language")
        """e.g. 'ar-AE', 'tr-TR', 'sv-SE'. Needs root (redroid / google_apis images);
        restarts the Android framework (~10-20 s)."""
        await self.adb("root", timeout=20)
        await asyncio.sleep(1.5)
        await self.shell(f"setprop persist.sys.locale {shlex.quote(locale)}; setprop ctl.restart zygote")
        await asyncio.sleep(5)
        await self.wait_booted(180)

    # ---- performance ------------------------------------------------------
    async def perf(self, package: str, measure_start: bool = True) -> dict:
        stats: dict = {"serial": self.serial, "package": package}
        if measure_start:
            await self.stop_app(package)
            out = await self.shell(
                f"am start -W -n $(cmd package resolve-activity --brief {shlex.quote(package)} | tail -1)",
                timeout=60)
            m = re.search(r"TotalTime:\s*(\d+)", out)
            stats["cold_start_ms"] = int(m.group(1)) if m else None
            await asyncio.sleep(2)
        mem = await self.shell(f"dumpsys meminfo {shlex.quote(package)} | grep -E 'TOTAL( PSS)?:|TOTAL '")
        m = re.search(r"TOTAL(?: PSS)?:?\s+(\d+)", mem)
        stats["memory_mb"] = round(int(m.group(1)) / 1024, 1) if m else None
        cpu = await self.shell(f"top -b -n 1 -o %CPU,ARGS | grep {shlex.quote(package)} | head -1")
        m = re.search(r"([\d.]+)\s+\S*" + re.escape(package.split(".")[-1]), cpu) or re.search(r"^\s*([\d.]+)", cpu)
        stats["cpu_pct"] = float(m.group(1)) if m else None
        gfx = await self.shell(f"dumpsys gfxinfo {shlex.quote(package)}")
        for key, pat in (("frames", r"Total frames rendered: (\d+)"),
                         ("janky_frames", r"Janky frames: (\d+)"),
                         ("janky_pct", r"Janky frames: \d+ \(([\d.]+)%\)"),
                         ("p90_frame_ms", r"90th percentile: (\d+)ms"),
                         ("p99_frame_ms", r"99th percentile: (\d+)ms")):
            m = re.search(pat, gfx)
            stats[key] = float(m.group(1)) if m else None
        await self.shell(f"dumpsys gfxinfo {shlex.quote(package)} reset >/dev/null")
        return stats

    # ---- notifications ----------------------------------------------------
    async def notifications(self, package: str | None = None) -> list[dict]:
        out = await self.shell("dumpsys notification --noredact", timeout=30)
        found = []
        for block in out.split("NotificationRecord(")[1:]:
            pkg = re.search(r"pkg=(\S+)", block)
            if package and (not pkg or pkg.group(1) != package):
                continue
            title = re.search(r"android\.title=\S+ \((.*?)\)", block)
            text = re.search(r"android\.text=\S+ \((.*?)\)", block)
            found.append({"package": pkg.group(1) if pkg else "?",
                          "title": title.group(1) if title else "",
                          "text": text.group(1) if text else ""})
        return found

    async def post_test_notification(self, title: str, text: str) -> None:
        """Posts a local notification from the shell (to test the notification UI itself)."""
        await self.shell(f"cmd notification post -S bigtext -t {shlex.quote(title)} df_test {shlex.quote(text)}")

    # ---- screen config, recording ----------------------------------------
    async def set_screen(self, width: int | None = None, height: int | None = None,
                         dpi: int | None = None) -> None:
        from .realdev import guard
        await guard(self, "changing the screen size")
        if width and height:
            await self.shell(f"wm size {int(width)}x{int(height)}")
        elif width is None and height is None and dpi is None:
            await self.shell("wm size reset; wm density reset")
        if dpi:
            await self.shell(f"wm density {int(dpi)}")
        if width and height:  # landscape types (KDS, POS) should also be shown landscape
            rot = 1 if width > height else 0
            await self.shell(f"settings put system accelerometer_rotation 0; settings put system user_rotation {rot}")
        elif width is None and height is None and dpi is None:
            await self.shell("settings put system user_rotation 0")
        self._size = None
        try:
            from .stream import HUB
            await HUB.reset(self.serial)  # the live video restarts at the new size
        except Exception:  # noqa: BLE001
            pass

    async def record(self, seconds: int, local_path: str) -> str:
        remote = "/sdcard/.df_rec.mp4"
        await self.shell(f"screenrecord --time-limit {min(int(seconds), 180)} {remote}",
                         timeout=seconds + 30)
        await self.adb("pull", remote, local_path, timeout=120)
        return local_path
