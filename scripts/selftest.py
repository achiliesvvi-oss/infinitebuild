"""End-to-end self-test against the fake adb, a local web page and a real mitmproxy.
Run from an EMPTY folder:
   INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=/tmp/df python /path/to/scripts/selftest.py"""
import asyncio
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ok_count = 0


def check(cond, msg):
    global ok_count
    if not cond:
        print("FAIL:", msg)
        sys.exit(1)
    ok_count += 1
    print("ok  ", msg)


class App(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/api/menu"):
            body, ctype = json.dumps({"items": [{"id": 1, "name": "Shawarma", "price": 9.5}]}), "application/json"
        elif self.path.startswith("/api/orders/"):
            self.send_response(500)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":"db timeout"}')
            return
        else:
            body = """<html><body><h1>Platter Admin</h1><button id=load onclick="
              fetch('/api/menu').then(r=>r.json()).then(d=>{document.getElementById('out').innerText=
              d.items.length+' items';});fetch('/api/orders/123');">Load menu</button>
              <div id=out></div><script>if(location.hash=='#boom'){setTimeout(()=>{throw new Error('kaboom')},10)}</script></body></html>"""
            ctype = "text/html"
        self.send_response(200)
        self.send_header("content-type", ctype)
        self.end_headers()
        self.wfile.write(body.encode())


ORDER_FLOW = """name: Order a shawarma
app: com.platter.demo
steps:
  - launch
  - wait_for: "Welcome"
  - tap: "Menu"
  - assert_text: "Shawarma"
  - visual: menu_screen
  - tap: "Shawarma"
  - assert_text: "Checkout"
  - screenshot: checkout
"""


async def main():
    Path("tests").mkdir(exist_ok=True)
    Path("tests/order_flow.yaml").write_text(ORDER_FLOW)
    srv = ThreadingHTTPServer(("127.0.0.1", 18080), App)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    from infinitebuild import fleet, mcp_server as M, network

    # ---------------- android tools via MCP functions
    st = await M.fleet_status()
    check("2 devices" in st and "FakePhone" in st, "fleet_status lists devices")
    await M.launch_app("com.platter.demo", "all")
    shot = await M.screenshot("0")
    check(shot[1].data[:2] == b"\xff\xd8" and "720x1280" in shot[0], "screenshot returns JPEG + size")
    from infinitebuild.device import _RAW_SUPPORT
    check(_RAW_SUPPORT.get("emulator-5554") is True, "screenshots use raw frames (no on-device PNG)")
    grid = await M.grid_screenshot()
    check(len(grid[1].data) > 1000, "grid screenshot of all devices")
    tree = await M.ui_tree("0")
    check('"Menu"' in tree and "*" in tree, "ui_tree shows clickable elements")
    r = await M.tap_text("all", "Menu")
    check("ok on 2/2" in r, "tap_text on all devices")
    tree = await M.ui_tree("1")
    check("Shawarma" in tree, "navigation happened on device 1")
    r = await M.set_screen("0", "tablet")
    d = (await fleet.devices("0"))[0]
    check(await d.size() == (1600, 2560), "set_screen tablet profile")
    await M.set_screen("0", "reset")
    n = await M.notifications("0", "com.platter.demo")
    check("New order #1042" in n, "notifications read from device")
    await M.tap_text("1", "Shawarma")
    c = await M.crashes("all")
    check("NullPointerException" in c and "emulator-5556" in c, "crash detection")
    check("1 items" not in (await M.fleet_profiles()) and "sunmi-t2s" in await M.fleet_profiles(), "Sunmi profiles listed")

    # ---------------- explorer
    from infinitebuild.explorer import Explorer
    ex = await Explorer((await fleet.devices("0"))[0], "com.platter.demo", Path("explore/t"),
                        settle=0.05, log=lambda m: None).run()
    titles = {s["title"] for s in ex["screens"]}
    check({"Welcome to Platter", "Menu", "Your orders", "Checkout"} <= titles, f"explorer mapped screens {titles}")
    check(not any("Log out" in json.dumps(s["path"]) for s in ex["screens"]), "explorer skipped Log out")
    check(len(list(Path(ex["tests_dir"]).glob("*.yaml"))) == len(ex["screens"]), "explorer generated tests")
    ex2 = await Explorer((await fleet.devices("1"))[0], "com.platter.demo", Path("explore/t2"),
                         settle=0.05, log=lambda m: None).run()
    check(len(ex2["crashes"]) >= 1, "explorer caught the crash on device 1")

    # ---------------- mitmproxy addon: capture, mocks, conditions
    network.clear()
    network.remove_mock(None)
    ports = network.start_proxy(["emulator-5554", "emulator-5556"])
    proxy = urllib.request.ProxyHandler({"http": f"http://127.0.0.1:{ports['emulator-5556']}"})
    opener = urllib.request.build_opener(proxy)
    opener.open("http://127.0.0.1:18080/api/menu?x=1", timeout=10).read()
    try:
        opener.open("http://127.0.0.1:18080/api/orders/9981", timeout=10)
    except Exception:
        pass
    time.sleep(0.8)
    flows = network.read_flows()
    check(len(flows) == 2 and all(f["device"] == "emulator-5556" for f in flows), "proxy tags calls with device")
    check('"Shawarma"' in flows[0]["resp_body"], "response body captured")
    rep = network.report(flows)
    check(rep["endpoints"][0]["endpoint"] == "GET 127.0.0.1/api/orders/:id" and rep["errors"] == 1,
          "api report collapses ids and ranks errors")
    network.add_mock(r"/api/menu", 402, {"error": "card declined"}, device="emulator-5556")
    time.sleep(0.3)
    try:
        opener.open("http://127.0.0.1:18080/api/menu", timeout=10)
        got = 200
    except urllib.error.HTTPError as e:
        got = e.code
    check(got == 402, "API mock served")
    network.remove_mock(None)
    network.set_conditions(["emulator-5556"], latency_ms=700)
    time.sleep(0.3)
    t0 = time.time()
    opener.open("http://127.0.0.1:18080/api/menu", timeout=10).read()
    check(time.time() - t0 >= 0.65, f"latency applied ({time.time() - t0:.2f}s)")
    network.set_conditions(["emulator-5556"], "offline")
    time.sleep(0.3)
    try:
        opener.open("http://127.0.0.1:18080/api/menu", timeout=10).read()
        offline = False
    except Exception:
        offline = True
    check(offline, "offline condition blocks traffic")
    network.set_conditions(["emulator-5556"], "good")
    network.stop_proxy()
    rep_txt = await M.api_report()
    check("/api/orders/:id" in rep_txt, "api_report MCP tool")
    calls = await M.api_calls(errors_only=True)
    cid = calls.splitlines()[1].split()[0]
    det = json.loads(await M.api_call_detail(cid))
    check("db timeout" in det["resp_body"], "api_call_detail shows error body")

    # ---------------- web devices
    r = await M.fleet_up("web-desktop:1,web-iphone:1", url="http://127.0.0.1:18080/")
    check("web-desktop: started 1" in r and "web-iphone: started 1" in r, "web devices started")
    st = await M.fleet_status()
    check("web-0" in st and "web-1" in st, "web devices appear in fleet")
    network.clear()
    r = await M.tap_text("web-0", "Load menu")
    await asyncio.sleep(1.0)
    tree = await M.ui_tree("web-0")
    check("1 items" in (await (await fleet.devices("web-0"))[0].shell("document.body.innerText")), "web tap works")
    flows = network.read_flows(device="web-0")
    check(any("/api/menu" in f["url"] and f["status"] == 200 for f in flows), "web API calls captured")
    check(any(f["status"] == 500 for f in flows), "web API errors captured")
    shot = await M.screenshot("web-1")
    check("390x844" in shot[0], "iphone web profile viewport")
    # the dashboard page itself must run in a real browser and list the devices (0.8.0-0.8.4 shipped a
    # script error that left it empty)
    from infinitebuild import dashboard as _dash
    from playwright.async_api import async_playwright
    os.environ.update(INFINITEBUILD_PRINTER="0", INFINITEBUILD_BT_PRINT="0")
    _runner = await _dash.start_dashboard(18797, "127.0.0.1")
    _errs = []
    async with async_playwright() as _pw:
        _b = await _pw.chromium.launch(headless=True, args=["--no-sandbox"] if os.geteuid() == 0 else [])
        _p = await _b.new_page()
        _p.on("pageerror", lambda e: _errs.append(str(e)))
        await _p.route_web_socket("**/ws/**", lambda ws: ws.close())  # no live video needed here
        await _p.goto(_dash.local_url(18797))
        # run the page's own refresh once, rather than waiting on its timers (slow on a busy CI box)
        _n = await _p.evaluate("(async()=>{lastDevs='';await load();return devs.length})()")
        _text = await _p.evaluate("document.getElementById('grid').innerText + ' ' + document.getElementById('count').textContent")
        await _b.close()
    # "open my devices" with the desktop app running: its own window, never a new browser tab
    os.environ["INFINITEBUILD_PORT"] = "18797"
    out = await M.open_dashboard("web-0")
    check("localhost:18797" in out and "Shown in" not in out, "no app running: open_dashboard gives the address")
    _shown = []
    _dash.APP_HOOK["show"] = lambda dev, view: _shown.append((dev, view))
    out = await M.open_dashboard("web-0", only_device=True)
    check("Shown in the InfiniteBuild app" in out and "http" not in out and _shown == [("web-0", "device")],
          "app running: open_dashboard brings the app's window to the device, no browser tab")
    _dash.APP_HOOK["show"] = None
    del os.environ["INFINITEBUILD_PORT"]
    before_up = len(await fleet.serials())
    out = await M.fleet_up()
    check("already running" in out and "open_dashboard" in out and len(await fleet.serials()) == before_up,
          "fleet_up with no mix starts nothing; it lists what's running")
    from infinitebuild.macapp import _starting_html
    check("location.replace" in _starting_html("http://localhost:1/?k=x") and "/health" in _starting_html("x"),
          "the app window waits for the dashboard instead of staying blank")
    await _runner.cleanup()
    check(not _errs, f"dashboard page runs without script errors {_errs[:1]}")
    check(_n >= 2 and "web-0" in _text and f"{_n} running" in _text, f"dashboard page lists the running devices ({_n})")
    Path("tests/web.yaml").write_text("""name: Admin web
platform: web
url: http://127.0.0.1:18080/
steps:
  - launch
  - mock: {match: "/api/menu", body: {items: [1, 2, 3]}}
  - tap: "Load menu"
  - assert_text: "3 items"
  - unmock
  - visual: admin_home
""")
    s = await M.run_test("tests/web.yaml", "all")
    check("2/2 passed" in s, f"web YAML test on both web devices: {s.splitlines()[0]}")

    # ---------------- android test + load test + CI + bug report
    s = await M.run_test("tests/order_flow.yaml", "0-1")
    check("1/2 passed" in s and "APP CRASHED: java.lang.NullPointerException" in s, "crash named in test failure")
    run_dir = s.split("report: ")[1].split("/summary.json")[0]
    b = await M.file_bug(run_dir, "emulator-5556")
    check("NullPointerException" in b and Path(b.split("bundle: ")[1].splitlines()[0]).exists(), "bug bundle")
    lt = await M.load_test("tests/web.yaml", "web-0,web-1", iterations=2)
    check("4/4 runs passed" in lt, "load test")
    from infinitebuild.ci import run_suite
    r = await run_suite("tests", await fleet.devices("all"), "ci-out")
    check(Path("ci-out/junit.xml").exists() and "InfiniteBuild" in Path("ci-out/summary.md").read_text(), "CI junit + summary")

    # ---------------- dashboard
    from aiohttp.test_utils import TestClient, TestServer
    from infinitebuild.dashboard import make_app
    async with TestClient(TestServer(make_app()), cookies={"ib_local": __import__("infinitebuild.dashboard", fromlist=["x"]).local_key()}) as c:
        devs = await (await c.get("/api/devices")).json()
        check(len(devs) == 4 and devs[0]["w"] == 720, "dashboard device list")
        img = await c.get("/shot/emulator-5554?w=200")
        check(img.status == 200 and (await img.read())[:2] == b"\xff\xd8", "dashboard live screenshot")
        await M.launch_app("com.platter.demo", "0")
        await c.post("/api/record/start", json={"serial": "emulator-5554", "app": "com.platter.demo"})
        r = await (await c.post("/api/action", json={"serials": ["emulator-5554", "emulator-5556"],
                                                      "type": "tap", "x": 300, "y": 450})).json()
        check(r["ok"] == 2, "dashboard mirrored tap to 2 devices")
        await c.post("/api/action", json={"serials": ["emulator-5554"], "type": "key", "key": "BACK"})
        rec = await (await c.post("/api/record/stop", json={"name": "rec1"})).json()
        check("tap: Menu" in rec["yaml"] and "- back" in rec["yaml"], "recorder wrote YAML with tap-by-text")
        fl = await (await c.get("/api/flows")).json()
        check(len(fl) > 0, "dashboard API feed")
        check((await c.get("/files/../../etc/passwd")).status == 404, "file server blocks path escape")
        if os.environ.get("FAKE_H264"):
            ws = await c.ws_connect("/ws/stream/emulator-5554")
            kinds, cfg = [], None
            while len(kinds) < 40:
                m = await asyncio.wait_for(ws.receive(), 10)
                if m.type.name == "TEXT":
                    cfg = json.loads(m.data)
                else:
                    kinds.append(m.data[0])
            check(cfg and cfg["codec"].startswith("avc1.") and kinds[0] == 1, "live H.264 stream: config + key frame first")
            ws2 = await c.ws_connect("/ws/stream/emulator-5554")
            first = []
            while len(first) < 2:
                m = await asyncio.wait_for(ws2.receive(), 10)
                first.append("config" if m.type.name == "TEXT" else m.data[0])
            from infinitebuild.stream import HUB
            check(first == ["config", 1] and len([t for t in HUB.tasks.values() if not t.done()]) == 1,
                  "late viewer starts on a key frame, one shared encoder")
            await ws.close(); await ws2.close()
    await M.fleet_down(include_web=True) if False else await (__import__("infinitebuild.web", fromlist=["x"]).WEB_FLEET.down())
    print(f"\nALL {ok_count} CHECKS PASSED")
    os._exit(0)


asyncio.run(main())
