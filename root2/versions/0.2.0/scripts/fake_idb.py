#!/usr/bin/env python3
"""Fake `idb` for InfiniteBuild's iOS tests (works in POINTS, like the real one)."""
import fcntl, json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
STATE = Path(os.environ.get("FAKE_IOS_STATE", "/tmp/fakeios/state.json"))
STATE.parent.mkdir(parents=True, exist_ok=True)
_LOCK = open(str(STATE) + ".lock", "w")
fcntl.flock(_LOCK, fcntl.LOCK_EX)  # one fake command at a time, like the real CoreSimulator
a = sys.argv[1:]
udid = a[a.index("--udid") + 1]; a = [x for i, x in enumerate(a) if x != "--udid" and (i == 0 or a[i-1] != "--udid")]
s = json.loads(STATE.read_text()); d = s["devices"][udid]
from fake_xcrun_screens import SCREENS, NAV  # noqa: E402
ipad = d["type"].startswith("iPad")
if a[0] == "describe":
    w, h, pw, ph = (1640, 2360, 820, 1180) if ipad else (1179, 2556, 393, 852)
    print(json.dumps({"screen_dimensions": {"width": w, "height": h, "width_points": pw, "height_points": ph, "density": w / pw}}))
elif a[:2] == ["ui", "describe-all"]:
    print(json.dumps([{"AXLabel": t, "type": k, "frame": {"x": x, "y": y, "width": bw, "height": bh}, "enabled": True,
                       "AXUniqueId": t.lower().replace(" ", "_")} for t, k, x, y, bw, bh in SCREENS[d["screen"]]]))
elif a[:2] == ["ui", "tap"]:
    x, y = float(a[2]), float(a[3]); d.setdefault("taps", []).append([x, y])
    for t, k, bx, by, bw, bh in SCREENS[d["screen"]]:
        if k == "Button" and bx <= x <= bx + bw and by <= y <= by + bh:
            d["screen"] = NAV.get((d["screen"], t), d["screen"])
    STATE.write_text(json.dumps(s))
elif a[:2] == ["ui", "text"]:
    d.setdefault("typed", []).append(a[2]); STATE.write_text(json.dumps(s))
elif a[:2] in (["ui", "key"], ["ui", "button"], ["ui", "swipe"]):
    d.setdefault("events", []).append(a[1:]);
    if a[:3] == ["ui", "button", "HOME"]: d["screen"] = "springboard"
    STATE.write_text(json.dumps(s))
elif a[0] == "video-stream":
    sys.stdout.buffer.write(open(os.environ["FAKE_H264"], "rb").read() if os.environ.get("FAKE_H264") else b"")
else:
    print("unsupported: " + " ".join(a), file=sys.stderr); sys.exit(1)
