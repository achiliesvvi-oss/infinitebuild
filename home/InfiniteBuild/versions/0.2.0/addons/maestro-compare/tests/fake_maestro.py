#!/usr/bin/env python3
"""maestro stand-in. A flow fails when the build installed on the device has a marker the flow
lists in a `# fails-with: marker` comment; `takeScreenshot: name` writes name.png (the colour
depends on the build). Sleeps FAKE_SECONDS so parallelism can be measured."""
import os, sys, time, zlib, struct
from pathlib import Path
a = sys.argv[1:]
dev = a[a.index("--device") + 1]
flow = Path(a[a.index("test") + 1])
out = Path(a[a.index("--output") + 1])
build = (Path(os.environ["FAKE_STATE"]) / dev).read_text() if (Path(os.environ["FAKE_STATE"]) / dev).exists() else ""
text = flow.read_text()
Path(os.environ["FAKE_STATE"], "calls.log").open("a").write(f"{time.time():.2f} {dev} {flow.name} {' '.join(a)}\n")
time.sleep(float(os.environ.get("FAKE_SECONDS", "0.6")))

def png(path, rgb):
    raw = b"".join(b"\x00" + bytes(rgb) * 8 for _ in range(8))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

fails = [l.split(":", 1)[1].strip() for l in text.splitlines() if l.strip().startswith("# fails-with:")]
bad = next((m for m in fails if m in build), None)
step = 0
for line in text.splitlines():
    if line.startswith("- takeScreenshot:"):
        png(Path.cwd() / (line.split(":", 1)[1].strip() + ".png"), (200, 40, 40) if "red" in build else (240, 240, 240))
        step += 1
        if bad and step >= 2:
            break
name = flow.stem
if bad:
    out.write_text(f'<testsuite><testcase name="{name}"><failure message="Assertion is false: &quot;Order #1042&quot; is visible ({bad})"/></testcase></testsuite>')
    print(f"FAILED {name}"); sys.exit(1)
out.write_text(f'<testsuite><testcase name="{name}"/></testsuite>')
print(f"PASSED {name}")
