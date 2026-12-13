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

STATE = Path(os.environ.get("FAKE_ADB_STATE", "/tmp/fakeadb"))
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
    "checkout": [("Checkout", False, (60, 120, 660, 200)), ("Pay now", True, (100, 900, 620, 1000))],
}
NAV = {("home", "Menu"): "menu", ("home", "Orders"): "orders", ("menu", "Shawarma"): "checkout",
       ("menu", "Falafel"): "checkout"}


def load(s):
    p = STATE / f"{s}.json"
    return json.loads(p.read_text()) if p.exists() else {"screen": "launcher", "stack": [], "crash": "", "size": None}


def save(s, st):
    (STATE / f"{s}.json").write_text(json.dumps(st))


def xml(screen):
    nodes = "".join(
        f'<node text="{t}" resource-id="{PKG}:id/{t.lower().replace(" ", "_").replace("#", "")}" '
        f'class="android.widget.{"Button" if c else "TextView"}" content-desc="" clickable="{str(c).lower()}" '
        f'bounds="[{b[0]},{b[1]}][{b[2]},{b[3]}]" />' for t, c, b in SCREENS[screen])
    return f"<?xml version='1.0' encoding='UTF-8' ?><hierarchy rotation=\"0\">" \
           f"<node class=\"android.widget.FrameLayout\" bounds=\"[0,0][{W},{H}]\">{nodes}</node></hierarchy>"


def png(serial, screen):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), (245, 245, 250) if screen != "launcher" else (30, 60, 90))
    d = ImageDraw.Draw(img)
    for t, c, b in SCREENS[screen]:
        d.rectangle(b, fill=(124, 92, 255) if c else (230, 230, 240))
        d.text((b[0] + 20, b[1] + 30), t, fill=(255, 255, 255) if c else (20, 20, 20))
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
        elif part.startswith("getprop ro.product.model"):
            out.append("FakePhone")
        elif part.startswith("getprop ro.build.version.release"):
            out.append("14")
        elif part.startswith("getprop ro.product.cpu.abi"):
            out.append("arm64-v8a")
        elif part.startswith("getprop ro.kernel.qemu"):
            out.append("1")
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
            out.append(xml(st["screen"]))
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
            for t, c, b in SCREENS[st["screen"]]:
                if c and b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                    if serial == "emulator-5556" and t == "Shawarma":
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
            st["installed"] = False
        elif part.startswith("cmd connectivity airplane-mode"):
            st.setdefault("airplane", []).append(part.split()[-1])
        elif part.startswith("am broadcast"):
            st.setdefault("broadcasts", []).append(part)
        elif part.startswith("input text RR"):
            st["reloads"] = st.get("reloads", 0) + 1
        elif part.startswith("pm list packages com.google") or part.startswith("pm list packages com.android.vending"):
            if serial == "emulator-5554":
                out.append("package:" + part.split()[-1])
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
