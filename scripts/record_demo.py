"""Record docs/demo.gif: the real dashboard driving real browser devices.

    python3 scripts/record_demo.py            # needs playwright's Chromium and ffmpeg

It starts the dashboard and four web devices (iPhone, iPad, Android, desktop) on a small demo
ordering page, then runs the same steps on every device at once, as Claude would with do_steps,
while it films the dashboard. Nothing here is mocked: the frames are the dashboard's own streams.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
WORK = Path(tempfile.mkdtemp(prefix="ib-demo-"))
os.environ.setdefault("INFINITEBUILD_HOME", str(WORK / "home"))
os.environ.update(INFINITEBUILD_PRINTER="0", INFINITEBUILD_BT_PRINT="0", INFINITEBUILD_TELEMETRY="off")
PORT = int(os.environ.get("DEMO_PORT", "8799"))
SHOP_PORT = PORT + 1
OUT = Path(os.environ.get("DEMO_OUT", ROOT / "docs" / "demo.gif"))

SHOP = """<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Corner Café</title>
<style>
 body{margin:0;font:16px/1.4 -apple-system,system-ui,sans-serif;background:#faf7f2;color:#2a2118}
 header{background:#2a2118;color:#faf7f2;padding:18px 20px;font-weight:700;font-size:20px;display:flex;justify-content:space-between}
 .basket{background:#e8a33d;color:#2a2118;border-radius:99px;padding:2px 12px;font-size:16px}
 main{padding:16px;display:grid;gap:12px;grid-template-columns:repeat(auto-fill,minmax(220px,1fr))}
 .item{background:#fff;border-radius:14px;padding:16px;box-shadow:0 1px 3px #0001;display:flex;flex-direction:column;gap:8px}
 .item b{font-size:18px} .price{color:#8a6d4b}
 button{border:0;border-radius:10px;padding:12px;font:600 16px system-ui;background:#2a2118;color:#fff}
 #pay{margin:0 16px 16px;width:calc(100% - 32px);background:#2f8f5b;display:none}
 #done{display:none;margin:24px 16px;padding:20px;border-radius:14px;background:#2f8f5b;color:#fff;font-weight:700;font-size:20px;text-align:center}
</style></head><body>
<header>Corner Café <span class=basket id=count>0</span></header>
<main>
 <div class=item><b>Flat white</b><span class=price>£3.40</span><button id=add_flat_white onclick="add()">Add</button></div>
 <div class=item><b>Croissant</b><span class=price>£2.80</span><button id=add_croissant onclick="add()">Add</button></div>
 <div class=item><b>Banana bread</b><span class=price>£3.10</span><button id=add_banana onclick="add()">Add</button></div>
</main>
<button id=pay onclick="placeOrder()">Pay</button><div id=done>✓ Order placed</div>
<script>
let n=0;function add(){n++;count.textContent=n;pay.style.display='block'}
function placeOrder(){done.style.display='block';pay.style.display='none';document.querySelector('main').style.opacity=.35}
</script></body></html>"""


async def main() -> None:
    from aiohttp import web
    from playwright.async_api import async_playwright
    from infinitebuild import dashboard
    from infinitebuild.web import WEB_FLEET

    shop = web.Application()
    shop.router.add_get("/", lambda r: web.Response(text=SHOP, content_type="text/html"))
    shop_runner = web.AppRunner(shop, access_log=None)
    await shop_runner.setup()
    await web.TCPSite(shop_runner, "127.0.0.1", SHOP_PORT).start()
    url = f"http://127.0.0.1:{SHOP_PORT}/"

    runner = await dashboard.start_dashboard(PORT, "127.0.0.1")
    serials = []
    for profile in ("iphone", "android", "ipad", "desktop"):
        serials += await WEB_FLEET.up(1, profile=profile, url=url)
    devs = [WEB_FLEET.devices[s] for s in serials]

    frames = WORK / "frames"
    frames.mkdir()
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        await page.goto(dashboard.local_url(PORT))
        await page.wait_for_timeout(4000)  # streams connect
        stop = asyncio.Event()

        async def film():
            i = 0
            while not stop.is_set():
                await page.screenshot(path=str(frames / f"{i:04d}.png"))
                i += 1
                await asyncio.sleep(0.12)

        filmer = asyncio.create_task(film())
        await asyncio.sleep(1.5)
        for step in ("#add_flat_white", "#add_croissant", "#add_banana", "#pay"):
            res = await asyncio.gather(*(d.page.click(step, timeout=4000) for d in devs), return_exceptions=True)
            for d, r in zip(devs, res):  # every device at once
                if isinstance(r, Exception):
                    print(f"{d.serial} {d.profile} {step}: {str(r).splitlines()[0]}", file=sys.stderr)
            await asyncio.sleep(1.3)
        await asyncio.sleep(2.5)
        stop.set()
        await filmer
        await browser.close()

    await WEB_FLEET.down()
    await runner.cleanup()
    await shop_runner.cleanup()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    vf = "fps=8,scale=1100:-1:flags=lanczos"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-framerate", "8", "-i", str(frames / "%04d.png"),
                    "-vf", f"{vf},palettegen=max_colors=128:stats_mode=diff", str(WORK / "pal.png")], check=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-framerate", "8", "-i", str(frames / "%04d.png"),
                    "-i", str(WORK / "pal.png"), "-lavfi", f"{vf}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle",
                    "-loop", "0", str(OUT)], check=True)
    shutil.copy(frames / sorted(os.listdir(frames))[-1], WORK / "last.png")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB, {len(os.listdir(frames))} frames); last frame: {WORK / 'last.png'}")


if __name__ == "__main__":
    asyncio.run(main())
