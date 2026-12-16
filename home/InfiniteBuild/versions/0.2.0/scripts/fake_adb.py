#!/usr/bin/env python3
"""A fake `adb` that simulates a few devices running a tiny restaurant app.
Used only for InfiniteBuild's self-test (no emulator needed).
emulator-5556 is rigged to crash when 'Shawarma' is tapped."""
import io
import json
import os
import re
import sys
from pathlib import Path

import tempfile
STATE = Path(os.environ.get("FAKE_ADB_STATE") or Path(tempfile.gettempdir()) / "fakeadb")
STATE.mkdir(exist_ok=True)
SERIALS = os.environ.get("FAKE_ADB_DEVICES", "emulator-5554,emulator-5556").split(",")
PKG = "com.platter.demo"
W, H = 720, 1280

SCREENS = {
    "launcher": [],
    "home": [("Welcome to Platter", False, (60, 120, 660, 200)), ("Menu", True, (100, 400, 620, 500)),
             ("Orders", True, (100, 540, 620, 640)), ("Log out", True, (100, 1100, 620, 1180))],
    "menu": [("Menu", False, (60, 120, 660, 200)), ("Shawarma", True, (100, 300, 620, 400)),
             ("Falafel", True, (100, 440, 620, 540))],
    "orders": [("Your orders", False, (60, 120, 660, 200)), ("Order #1042", True, (100, 300, 620, 400))],
    "checkout": [("Checkout", False, (60, 120, 660, 200)), ("Pay now", True, (100, 900, 620, 1000)),
                 ("", True, (620, 40, 680, 100)), ("Tax included", False, (100, 1040, 620, 1080), (214, 214, 222))],
}
NAV = {("home", "Menu"): "menu", ("home", "Orders"): "orders", ("menu", "Shawarma"): "checkout",
       ("menu", "Falafel"): "checkout"}


def load(s):
    p = STATE / f"{s}.json"
    return json.loads(p.read_text()) if p.exists() else {"screen": "launcher", "stack": [], "crash": "", "size": None}


def save(s, st):
    (STATE / f"{s}.json").write_text(json.dumps(st))


def els(screen, st=None):
    """What a screen shows for the installed build. An APK file's text can hold markers:
    bug:shawarma-crash, bug:orders-empty, bug:dark-pay (Pay now missing in dark mode),
    feature:allergens, fix:shawarma (emulator-5556 stops crashing)."""
    st = st or {}
    build = st.get("build", "")
    out = list(SCREENS[screen])
    if screen == "orders" and "bug:orders-empty" in build:
        out = [e for e in out if e[0] != "Order #1042"]
    if screen == "menu" and "feature:allergens" in build:
        out.append(("Allergens: contains sesame", False, (100, 580, 620, 640)))
    if screen == "checkout" and "bug:dark-pay" in build and st.get("night"):
        out = [e for e in out if e[0] != "Pay now"]
    return out


def xml(screen, st=None):
    nodes = "".join(
        f'<node text="{e[0]}" resource-id="{PKG + ":id/" + e[0].lower().replace(" ", "_").replace("#", "") if e[0] else ""}" '
        f'class="android.widget.{("Button" if e[0] else "ImageButton") if e[1] else "TextView"}" content-desc="" clickable="{str(e[1]).lower()}" '
        f'bounds="[{e[2][0]},{e[2][1]}][{e[2][2]},{e[2][3]}]" />' for e in els(screen, st))
    return f"<?xml version='1.0' encoding='UTF-8' ?><hierarchy rotation=\"0\">" \
           f"<node class=\"android.widget.FrameLayout\" bounds=\"[0,0][{W},{H}]\">{nodes}</node></hierarchy>"


def png(serial, screen):
    from PIL import Image, ImageDraw
    st = load(serial)
    bg = (30, 60, 90) if screen == "launcher" else ((28, 28, 34) if st.get("night") else (245, 245, 250))
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    for e in els(screen, st):
        t, c, b = e[:3]
        d.rectangle(b, fill=(124, 92, 255) if c else (230, 230, 240))
        fg = e[3] if len(e) > 3 else ((255, 255, 255) if c else (20, 20, 20))
        for dy in range(0, 12, 2):  # thick enough to measure contrast
            d.text((b[0] + 20, b[1] + 12 + dy), t, fill=fg)
    d.text((20, 40), serial, fill=(120, 120, 120))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def shell(serial, cmd):
    st = load(serial)
    out = []
    for part in [c.strip() for c in re.split(r";|&&", cmd) if c.strip()]:
        if part.startswith("getprop sys.boot_completed"):
            out.append("1")
        elif part.startswith("getprop ro.product.model") and not serial.startswith("emulator-"):
            out.append("SM-S911B")
        elif part.startswith("getprop ro.product.model"):
            out.append("FakePhone")
        elif part.startswith("getprop ro.build.version.release"):
            out.append("14")
        elif part.startswith("getprop ro.product.cpu.abi"):
            out.append("arm64-v8a")
        elif part.startswith("getprop ro.kernel.qemu"):
            out.append("1" if serial.startswith("emulator-") else "")
        elif part.startswith("getprop ro.product.manufacturer"):
            out.append("Google" if serial.startswith("emulator-") else "samsung")
        elif part.startswith("dumpsys battery"):
            out.append("  level: 82")
        elif part.startswith("getprop"):
            out.append("")
        elif part.startswith("wm size"):
            if "reset" in part:
                st["size"] = None
            elif re.search(r"\d+x\d+", part):
                st["size"] = re.search(r"\d+x\d+", part).group(0)
            out.append(f"Physical size: {W}x{H}" + (f"\nOverride size: {st['size']}" if st["size"] else ""))
        elif part.startswith("uiautomator dump"):
            pass
        elif part.startswith("cat /sdcard/.df_ui.xml"):
            out.append(xml(st["screen"], st))
        elif part.startswith("monkey -p"):
            if PKG in part:
                st["screen"], st["stack"] = "home", []
                out.append("Events injected: 1")
            else:
                out.append("** No activities found to run, monkey aborted.")
        elif part.startswith("am force-stop"):
            st["screen"], st["stack"] = "launcher", []
        elif part.startswith("input tap"):
            x, y = map(int, part.split()[2:4])
            for e in els(st["screen"], st):
                t, c, b = e[:3]
                if c and b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                    build = st.get("build", "")
                    if t == "Shawarma" and ("bug:shawarma-crash" in build or
                                            (serial == "emulator-5556" and "fix:shawarma" not in build)):
                        st["crash"] = (f"--------- beginning of crash\nE/AndroidRuntime( 1234): FATAL EXCEPTION: main\n"
                                       f"E/AndroidRuntime( 1234): Process: {PKG}, PID: 1234\n"
                                       f"E/AndroidRuntime( 1234): java.lang.NullPointerException: price was null\n"
                                       f"E/AndroidRuntime( 1234): \tat {PKG}.MenuActivity.onItemClick(MenuActivity.kt:88)")
                        st["screen"], st["stack"] = "launcher", []
                    elif (st["screen"], t) in NAV:
                        st["stack"].append(st["screen"])
                        st["screen"] = NAV[(st["screen"], t)]
                    break
        elif part.startswith("input keyevent"):
            code = part.split()[-1]
            if code == "4":
                st["screen"] = st["stack"].pop() if st["stack"] else "launcher"
            elif code == "3":
                st["screen"], st["stack"] = "launcher", []
        elif part.startswith("input text") and not part.startswith("input text RR"):
            st.setdefault("typed", []).append(part[len("input text "):].strip("'").replace("%s", " "))
        elif part.startswith("input") and not part.startswith("input text RR"):
            pass
        elif part.startswith("pm path"):
            if st.get("installed"):
                out.append("package:/data/app/" + part.split()[-1] + "/base.apk")
        elif part.startswith("pm uninstall"):
            name = part.split()[-1]
            st["pkgs"] = [p for p in st.get("pkgs", [PKG]) if p != name]
            st.setdefault("uninstalled", []).append(name)
            if name == PKG:
                st["installed"] = False
        elif part.startswith("cmd connectivity airplane-mode"):
            st.setdefault("airplane", []).append(part.split()[-1])
        elif part.startswith("am broadcast"):
            st.setdefault("broadcasts", []).append(part)
            out.append("Broadcasting: Intent { act=... }\nBroadcast completed: result=0")
        elif part.startswith("cmd uimode night"):
            st["night"] = part.split()[-1] == "yes"
        elif part.startswith("wm density"):
            out.append("Physical density: 420")
        elif part.startswith("cmd package resolve-activity"):
            out.append(f"priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=true\n{PKG}/.MainActivity")
        elif part.startswith("am start -W"):
            st["screen"], st["stack"] = "home", []
            st["starts"] = st.get("starts", 0) + 1
            ms = [812, 640, 705][(st["starts"] - 1) % 3]
            out.append(f"Starting: Intent {{ cmp={PKG}/.MainActivity }}\nStatus: ok\nLaunchState: COLD\n"
                       f"Activity: {PKG}/.MainActivity\nTotalTime: {ms}\nWaitTime: {ms + 4}\nComplete")
        elif part.startswith("am start"):
            st["screen"], st["stack"] = "home", []
            st.setdefault("am_start", []).append(part)
        elif part.startswith("cmd locale set-app-locales"):
            st["app_locale"] = part.split("--locales")[1].split()[0]
        elif part.startswith("dumpsys gfxinfo") and part.rstrip().endswith("reset >/dev/null"):
            st["gfx_reset"] = True
        elif part.startswith("dumpsys gfxinfo"):
            out.append("Stats since: 1234ns\nTotal frames rendered: 120\nJanky frames: 18 (15.00%)\n"
                       "50th percentile: 9ms\n90th percentile: 21ms\n95th percentile: 28ms\n99th percentile: 45ms\n"
                       "Number Missed Vsync: 3\nNumber Slow UI thread: 7\nNumber Slow bitmap uploads: 1")
        elif part.startswith("logcat") and "InfiniteBuildPrint" in part:
            out.append("\n".join(st.get("btlog", [])))
        elif part.startswith("input text RR"):
            st["reloads"] = st.get("reloads", 0) + 1
        elif part.startswith("pm list packages com.google") or part.startswith("pm list packages com.android.vending"):
            if serial == "emulator-5554":
                out.append("package:" + part.split()[-1])
        elif part.startswith("pm list packages -3"):
            out.append("\n".join("package:" + p for p in st.get("pkgs", [PKG])))
        elif part.startswith("pm list packages"):
            out.append("package:com.android.settings\npackage:com.android.email\npackage:com.android.egg\npackage:" + PKG)
        elif part.startswith("pm disable-user"):
            st.setdefault("disabled", []).append(part.split()[4])
        elif part.startswith("dumpsys package com.google.android.gms"):
            out.append("    versionName=24.47.33 (190400-705592033)")
        elif part.startswith("pidof com.google.android.gms"):
            out.append("1777" if serial == "emulator-5554" else "")
        elif part.startswith("content query --uri content://com.google.android.gsf.gservices"):
            out.append("Row: 0 name=android_id, value=3987654321234567890" if serial == "emulator-5554" else "")
        elif part.startswith("settings put global development_settings_enabled"):
            st["dev_mode"] = True
        elif part.startswith("am set-debug-app"):
            st["debug_app"] = part.split()[-1]
        elif part.startswith("logcat -d -b crash"):
            out.append(st["crash"])
        elif part.startswith("logcat -b all -c"):
            st["crash"] = ""
        elif part.startswith("logcat"):
            out.append("12-13 03:00:00.000 I/Platter( 1234): started")
        elif part.startswith("dumpsys window"):
            out.append(f"  mCurrentFocus=Window{{1 u0 {PKG if st['screen'] != 'launcher' else 'com.android.launcher3'}/.Main}}")
        elif part.startswith("dumpsys notification"):
            out.append(f"NotificationRecord(0x1: pkg={PKG} user=UserHandle{{0}} id=1)\n android.title=String (New order #1042)\n android.text=String (2x Shawarma)")
        else:
            out.append("")
    save(serial, st)
    return "\n".join(o for o in out if o is not None)


def main():
    a = sys.argv[1:]
    if a[:1] == ["devices"]:
        print("List of devices attached")
        for s in SERIALS:
            print(f"{s}\tdevice")
        return
    if a[:1] in (["connect"], ["disconnect"]):
        print("connected to " + a[1])
        return
    if a[0] == "-s":
        serial, a = a[1], a[2:]
        if serial not in SERIALS:
            print(f"error: device '{serial}' not found", file=sys.stderr)
            sys.exit(1)
        if a[:3] == ["exec-out", "screencap", "-p"]:
            sys.stdout.buffer.write(png(serial, load(serial)["screen"]))
            return
        if a == ["exec-out", "screencap"]:  # raw: w, h, format=1 (RGBA), colorspace, pixels
            import struct
            from PIL import Image
            img = Image.open(io.BytesIO(png(serial, load(serial)["screen"]))).convert("RGBA")
            sys.stdout.buffer.write(struct.pack("<IIII", W, H, 1, 1) + img.tobytes())
            return
        if a[:2] == ["exec-out", "screenrecord"] and os.environ.get("FAKE_H264_STATIC"):
            import time as _t; _t.sleep(30)  # a still screen: the recorder sends nothing
            return
        if a[:2] == ["exec-out", "screenrecord"]:
            sys.stdout.buffer.write(open(os.environ["FAKE_H264"], "rb").read() if os.environ.get("FAKE_H264") else b"")
            return
        if a[0] == "shell":
            print(shell(serial, " ".join(a[1:])))
            return
        if a[0] == "install":
            st = load(serial)
            st["installed"] = True
            try:
                st["build"] = Path(a[-1]).read_text(errors="ignore")[:2000]
            except OSError:
                st["build"] = ""
            import re as _re
            for extra in _re.findall(r"pkg:([\w.]+)", st["build"]):
                st.setdefault("pkgs", [PKG])
                if extra not in st["pkgs"]:
                    st["pkgs"].append(extra)
            st["installs"] = st.get("installs", []) + ["fastdeploy" if "--fastdeploy" in a else "full"]
            save(serial, st)
            print("Success")
            return
        if a[0] == "reverse":
            st = load(serial); st["reverse"] = a[1:]; save(serial, st)
            return
        if a[0] in ("root", "install", "push", "pull", "wait-for-device", "emu"):
            if a[0] == "root":
                print("restarting adbd as root")
            return
    print("unsupported: " + " ".join(a), file=sys.stderr)
    sys.exit(1)


main()
