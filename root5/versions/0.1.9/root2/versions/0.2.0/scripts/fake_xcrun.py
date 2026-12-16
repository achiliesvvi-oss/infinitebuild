#!/usr/bin/env python3
"""Fake `xcrun simctl` for InfiniteBuild's iOS tests: simulators with a tiny 'store app'."""
import fcntl, io, json, os, sys, uuid
from pathlib import Path
STATE = Path(os.environ.get("FAKE_IOS_STATE", "/tmp/fakeios/state.json"))
STATE.parent.mkdir(parents=True, exist_ok=True)
_LOCK = open(str(STATE) + ".lock", "w")
fcntl.flock(_LOCK, fcntl.LOCK_EX)  # one fake command at a time, like the real CoreSimulator
RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-18-2"
TYPES = ["iPhone 15", "iPhone 16", "iPhone 16 Pro", "iPhone 16 Pro Max", "iPhone SE (3rd generation)",
         "iPad (10th generation)", "iPad Pro 13-inch (M4)", "iPad mini (A17 Pro)"]
PX = {"iPad": (1640, 2360)}
sys.path.insert(0, str(Path(__file__).parent))
from fake_xcrun_screens import SCREENS  # noqa: E402

def load():
    try: return json.loads(STATE.read_text())
    except (OSError, ValueError): return {"devices": {}}
def save(s):
    STATE.parent.mkdir(parents=True, exist_ok=True); STATE.write_text(json.dumps(s))
def png(dev):
    from PIL import Image, ImageDraw
    w, h = (1640, 2360) if dev["type"].startswith("iPad") else (1179, 2556)
    sc = w / (820 if dev["type"].startswith("iPad") else 393)
    img = Image.new("RGB", (w, h), (250, 250, 252)); d = ImageDraw.Draw(img)
    for t, kind, x, y, bw, bh in SCREENS[dev["screen"]]:
        d.rectangle([x*sc, y*sc, (x+bw)*sc, (y+bh)*sc], fill=(0, 122, 255) if kind == "Button" else (220, 220, 225))
        d.text((x*sc+20, y*sc+20), t, fill=(0, 0, 0))
    b = io.BytesIO(); img.save(b, "PNG"); return b.getvalue()

a = sys.argv[1:]
assert a[0] == "simctl", a
a = a[1:]; s = load(); devs = s["devices"]
if a[:2] == ["list", "devices"]:
    print(json.dumps({"devices": {RUNTIME: [{"udid": u, "name": d["name"], "state": d["state"], "isAvailable": True} for u, d in devs.items()]}}))
elif a[:2] == ["list", "devicetypes"]:
    print(json.dumps({"devicetypes": [{"name": n, "identifier": "com.apple.CoreSimulator.SimDeviceType." + n.replace(" ", "-")} for n in TYPES]}))
elif a[:2] == ["list", "runtimes"]:
    print(json.dumps({"runtimes": [{"name": "iOS 17.5", "version": "17.5", "identifier": "rt17", "isAvailable": True},
                                   {"name": "iOS 18.2", "version": "18.2", "identifier": RUNTIME, "isAvailable": True}]}))
elif a[0] == "create":
    u = str(uuid.uuid4()).upper()
    devs[u] = {"name": a[1], "type": a[2].rsplit(".", 1)[-1].replace("-", " "), "state": "Shutdown", "screen": "springboard",
               "installed": [], "pushes": [], "appearance": "light", "location": None}
    save(s); print(u)
elif a[0] in ("boot", "shutdown", "delete", "bootstatus"):
    u = a[1]
    if a[0] == "boot": devs[u]["state"] = "Booted"
    if a[0] == "shutdown": devs[u]["state"] = "Shutdown"
    if a[0] == "delete": devs.pop(u, None)
    save(s)
elif a[0] == "io" and a[2] == "screenshot":
    Path(a[-1]).write_bytes(png(devs[a[1]]))
elif a[0] == "install":
    devs[a[1]]["installed"].append(Path(a[2]).name); save(s)
elif a[0] == "launch":
    d = devs[a[1]]; d["screen"] = "settings" if a[2] == "com.apple.Preferences" else "app"; save(s)
elif a[0] == "terminate":
    devs[a[1]]["screen"] = "springboard"; save(s)
elif a[0] == "openurl":
    devs[a[1]]["screen"] = "app"; save(s)
elif a[0] == "location":
    devs[a[1]]["location"] = a[3]; save(s)
elif a[0] == "push":
    devs[a[1]]["pushes"].append({"bundle": a[2], "payload": json.loads(Path(a[3]).read_text())}); save(s)
elif a[0] == "ui":
    devs[a[1]]["appearance"] = a[3]; save(s)
elif a[0] == "get_app_container":
    print("")
elif a[0] == "spawn":
    print("2026-12-13 12:00:00.000 Store[123:456] app started")
else:
    print("unsupported: " + " ".join(a), file=sys.stderr); sys.exit(1)
