#!/usr/bin/env python3
"""adb stand-in: `devices`, and `-s ID install -r -d APK` (remembers the APK's text per device)."""
import os, sys
from pathlib import Path
S = Path(os.environ["FAKE_STATE"]); S.mkdir(parents=True, exist_ok=True)
a = sys.argv[1:]
if a == ["devices"]:
    print("List of devices attached")
    for d in os.environ.get("FAKE_DEVICES", "emulator-5554,emulator-5556").split(","):
        print(f"{d}\tdevice")
elif a[0] == "-s" and a[2] == "install":
    (S / a[1]).write_text(Path(a[-1]).read_text())
    print("Success")
