"""Element refs + diffs, batch steps, device claims, tags, retries/flaky, history by commit, test
accounts, HTML reports, doctor, AI-tool connections, HTTP MCP with a token, accessibility, Maestro
export, share links, start time, jank, launch options, foldables, card taps, Bluetooth prints and
Linear bugs. Uses the fake adb. Run from an empty folder:
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=$PWD/home python /path/to/scripts/selftest_wave.py"""
import asyncio, base64, http.server, json, os, socket, subprocess, sys, threading, time, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tempfile as _tf
FAKE_STATE = Path(os.environ.get("FAKE_ADB_STATE") or Path(_tf.gettempdir()) / "fakeadb")
os.environ.setdefault("INFINITEBUILD_PRINTER", "0")
os.environ.setdefault("INFINITEBUILD_BT_PRINT", "0")
W = Path.cwd().resolve()
n = 0
def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c: sys.exit(1)
    n += 1
def fake(serial): return json.loads((FAKE_STATE / f"{serial}.json").read_text())
def put(serial, **kw):
    st = fake(serial); st.update(kw); (FAKE_STATE / f"{serial}.json").write_text(json.dumps(st))
def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]
def git(*a, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)

async def main():
    from infinitebuild import mcp_server as M, fleet, agent, claims, accounts, testrunner
    fleet.RESPECT_CLAIMS = True
    APP = "com.platter.demo"

    # ---- 1. snapshots, refs and "what changed"
    await M.launch_app(APP, "emulator-5554")
    snap = await M.snapshot("emulator-5554")
    check('@e2 [button] "Menu"' in snap and "@e3" in snap, "snapshot lists elements with refs")
    await M.record_flow("emulator-5554", APP)
    d = await M.tap_ref("emulator-5554", "@e2")
    check("settled in" in d and '+ @e2 [button] "Shawarma"' in d and '- [button] "Orders"' in d,
          "tap_ref returns only what changed, with fresh refs")
    d = await M.tap_ref("emulator-5554", "@e2")
    check('[button] "Pay now"' in d, "refs from the diff work for the next tap")
    r = await M.save_flow("emulator-5554", "via refs", str(W / "rec"))
    check("- tap: Menu" in r and "- tap: Shawarma" in r, "taps by ref are recorded as robust tap-by-text steps")
    try:
        await M.tap_ref("emulator-5554", "@e99")
        check(False, "stale ref rejected")
    except ValueError as e:
        check("snapshot again" in str(e), "an unknown ref asks for a new snapshot")

    # ---- 2. many steps in one call
    out = await M.do_steps("emulator-5554", "[launch, {tap: Orders}, {assert_text: Your orders}]", APP)
    check(out.startswith("✅ emulator-5554: 3 steps") and '"Order #1042"' in out, "do_steps runs a batch and shows the end screen")
    out = await M.do_steps("emulator-5554", "[launch, {tap: Nope}]", APP)
    check("❌" in out and "step 1" in out, "do_steps says which step failed")

    # ---- 3. claims between sessions
    r = await M.claim_devices(count=1)
    check("claimed 1: emulator-5554" in r, "claim a free device")
    os.environ["INFINITEBUILD_SESSION"] = "teammate"
    try:
        await M.tap_text("emulator-5554", "Orders")
        check(False, "blocked")
    except PermissionError as e:
        check("in use by another session" in str(e), "another session can't use a claimed device")
    check([x.serial for x in await fleet.devices("all")] == ["emulator-5556"], "for others, 'all' skips claimed devices")
    del os.environ["INFINITEBUILD_SESSION"]
    check([x.serial for x in await fleet.devices("all")] == ["emulator-5554"], "for me, 'all' means my claimed devices")
    check(await M.release_devices() == "released 1: emulator-5554", "release")
    (Path(os.environ["INFINITEBUILD_HOME"]) / "claims.json").write_text(json.dumps({"emulator-5556": {"owner": "gone#1", "pid": 999999}}))
    check(claims.all_claims() == {}, "claims of sessions that ended are cleaned up")
    fleet.RESPECT_CLAIMS = False

    # ---- 4. tags, retries, flaky, history by commit, accounts, report
    P = W / "app"; T = P / "tests"; T.mkdir(parents=True)
    (T / "orders.yaml").write_text(f"name: orders\ntags: [smoke]\napp: {APP}\nsteps:\n  - launch\n  - tap: Orders\n  - assert_text: Your orders\n")
    (T / "flaky.yaml").write_text(f"name: flaky test\ntags: [smoke, payments]\napp: {APP}\nsteps:\n  - launch\n  - assert_text: Welcome to Platter\n")
    (T / "pin.yaml").write_text(f"name: pin\ntags: [payments]\napp: {APP}\nsteps:\n  - launch\n  - type: \"${{account.manager.pin}}\"\n")
    (T / "crash.yaml").write_text(f"name: shawarma\ntags: [menu]\napp: {APP}\nplatform: android\nsteps:\n  - launch\n  - tap: Menu\n  - tap: Shawarma\n  - assert_text: Checkout\n")
    git("init", "-q", cwd=P); git("add", "-A", cwd=P); git("commit", "-qm", "first version", cwd=P)
    accounts.set_value("manager", "pin", "4321")
    check(oct(accounts.FILE.stat().st_mode)[-3:] == "600" and "4321" not in await M.test_accounts(), "accounts are private; Claude sees names only")
    orig, calls = testrunner.run_step, {"n": 0}
    async def flaky_once(dev, step, spec, out, res):
        if spec["name"] == "flaky test" and step == {"assert_text": "Welcome to Platter"} and calls["n"] == 0:
            calls["n"] += 1
            raise AssertionError("simulated timing problem")
        return await orig(dev, step, spec, out, res)
    testrunner.run_step = flaky_once
    devs = await fleet.devices("emulator-5554")
    r = await agent.run_suite(T, devs, tags="payments", runs_root=W / "runs")
    check(r["tests"] == 2 and {Path(s["file"]).name for s in r["summaries"]} == {"flaky.yaml", "pin.yaml"}, "tags pick only matching tests")
    check(r["failed"] == 0 and r["flaky"] == 1, "a test that passes on retry is flagged flaky, not failed")
    check("4321" in json.dumps(fake("emulator-5554").get("typed", [])), "${account.manager.pin} filled in at run time")
    check(Path(r["report"]).exists() and "flaky" in Path(r["report"]).read_text() and "data:image/jpeg" in Path(r["report"]).read_text(),
          "one-file HTML report with screenshots")
    check("4321" not in Path(r["report"]).read_text(), "secrets never appear in reports")
    testrunner.run_step = orig
    crashy = await fleet.devices("emulator-5556")  # rigged to crash on Shawarma
    r = await agent.run_suite(T, crashy, tags="menu", runs_root=W / "runs")
    res = r["summaries"][0]["results"][0]
    check(r["failed"] == 1 and not res.get("flaky"), f"a device-specific crash is retried on the same device and stays failed ({res['serial']})")
    await agent.run_suite(T, devs, tags="smoke", runs_root=W / "runs")
    (T / "orders.yaml").write_text((T / "orders.yaml").read_text().replace("Your orders", "Past orders"))
    git("commit", "-qam", "rename orders screen", cwd=P)
    r = await agent.run_suite(T, devs, tags="smoke", runs_root=W / "runs", retries=0)
    check(r["failed"] == 1 and r["commit"]["subject"] == "rename orders screen", "results recorded with the git commit")
    h = await M.test_history("orders", str(T))
    check("started failing at" in h and "rename orders screen" in h and "Last passed at" in h and "first version" in h,
          "test_history names the commit that broke it and the last good one")
    check("flaky.yaml: flaky 1x" in await M.flaky_tests(str(T)), "flaky_tests lists repeat offenders")
    (T / "secret.yaml").write_text(f"name: secret\napp: {APP}\nsteps:\n  - launch\n  - assert_text: {{text: \"code ${{account.manager.pin}}\", timeout: 1}}\n")
    r = await agent.run_suite(T / "secret.yaml", devs, runs_root=W / "runs", retries=0, report=False)
    err = r["summaries"][0]["results"][0]["error"]
    check("4321" not in err and "•••" in err, f"secrets are masked in error messages ({err[:70]}...)")

    # ---- 5. accessibility
    await M.do_steps("emulator-5554", "[launch, {tap: Menu}, {tap: Falafel}]", APP)
    a = await M.accessibility_check("emulator-5554")
    check("has no label" in a and "ImageButton" in a, "unlabeled icon button found")
    check("60×60px" in a and "48dp (126px)" in a, "too-small tap target found (48dp at this density)")
    check('"Tax included"' in a and "contrast about" in a and '"Pay now"' not in a.split("contrast")[0][-60:], "low-contrast text found")
    (T / "a11y.yaml").write_text(f"name: a11y\napp: {APP}\nsteps:\n  - launch\n  - tap: Menu\n  - tap: Falafel\n  - accessibility\n")
    r = await agent.run_suite(T / "a11y.yaml", devs, runs_root=W / "runs", retries=0, report=False)
    check(r["failed"] == 1 and "no label" in r["summaries"][0]["results"][0]["error"], "the accessibility step fails a test")

    # ---- 6. speed: start time, jank; launch options; fold; clipboard
    st = await M.start_time(APP, "emulator-5554", 3)
    check("median 705ms" in st and "best 640" in st, "cold start time (median of 3)")
    j = await M.frame_stats("emulator-5554", APP)
    check("120 frames, 18 janky (15.0%" in j and "p99 45ms" in j and fake("emulator-5554").get("gfx_reset"), "jank report after reset")
    (T / "perf.yaml").write_text(f"name: perf\napp: {APP}\nsteps:\n  - start_time: {{max_ms: 500, runs: 1}}\n")
    r = await agent.run_suite(T / "perf.yaml", devs, runs_root=W / "runs", retries=0, report=False)
    check(r["failed"] == 1 and "to start (limit 500ms" in r["summaries"][0]["results"][0]["error"], "start_time step enforces a limit")
    await M.launch_app(APP, "emulator-5554", locale="ar-AE", args='{"mode": "kiosk"}')
    st = fake("emulator-5554")
    check(st.get("app_locale") == "ar-AE" and "--es mode kiosk" in st["am_start"][-1], "launch in a language with launch arguments")
    await M.fold_device("emulator-5554", open=False)
    check(fake("emulator-5554")["size"] == "1080x2092", "fold to the outer screen")
    try:
        await M.clipboard("emulator-5554", "hi")
        check(False, "clipboard")
    except RuntimeError as e:
        check("type_text" in str(e), "Android clipboard limitation explained honestly")

    # ---- 7. POS hardware: card taps, Bluetooth printing
    r = await M.tap_card("emulator-5554", "declined", 12.5, APP)
    b = fake("emulator-5554")["broadcasts"][-1]
    check("com.infinitebuild.NFC_TAP" in b and "-p com.platter.demo" in b and "4000000000000002" in b and "amount_minor 1250" in b,
          "tap_card sends a declined test card to the app")
    from infinitebuild.printer import sample_receipt_bytes, list_receipts
    from infinitebuild.pos_hw import collect_bluetooth_prints
    raw = sample_receipt_bytes("2001", "23.40")
    chunks = [raw[i:i + 300] for i in range(0, len(raw), 300)]
    put("emulator-5554", btlog=[f"job=abc part={i + 1}/{len(chunks)} {base64.b64encode(c).decode()}" for i, c in enumerate(chunks)])
    got = await collect_bluetooth_prints((await fleet.devices("emulator-5554"))[0])
    check(len(got) == 1 and "23.40" in got[0]["text"] and "(bluetooth)" in got[0]["device"], "Bluetooth print job becomes a receipt")
    check(await collect_bluetooth_prints((await fleet.devices("emulator-5554"))[0]) == [], "each print job is collected once")

    # ---- 8. Maestro export
    out = await M.export_maestro(str(T), str(W / "maestro"))
    flow = (W / "maestro" / "orders.yaml").read_text()
    check("appId: com.platter.demo" in flow and "- launchApp" in flow and "- tapOn: Orders" in flow and "assertVisible" in flow,
          "tests export to Maestro flows")
    (T / "scan.yaml").write_text(f"name: scan\napp: {APP}\nsteps:\n  - launch\n  - scan: '5012345678900'\n")
    await M.export_maestro(str(T), str(W / "maestro"))
    check("# not supported in Maestro: {scan:" in (W / "maestro" / "scan.yaml").read_text(), "unsupported steps become comments")

    # ---- 9. share links: view only, and tunnel traffic can't reach the dashboard
    from infinitebuild.dashboard import start_dashboard
    port = free_port()
    import infinitebuild.share as share
    share.PORT = port
    runner = await start_dashboard(port)
    link = await M.share_link("emulator-5554", 5)
    token = link.split("/s/")[1].split()[0]
    def _get(path, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Cookie": "ib_local=" + __import__("infinitebuild.dashboard", fromlist=["x"]).local_key(), **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, ""

    async def get(path, headers=None):
        return await asyncio.to_thread(_get, path, headers)

    async def code(path, headers=None):
        return (await get(path, headers))[0]
    s1, body = await get(f"/s/{token}")
    s2, devj = await get(f"/s/{token}/devices")
    check(s1 == 200 and "View only" in body and s2 == 200 and [x["serial"] for x in json.loads(devj)["devices"]] == ["emulator-5554"],
          "share page shows only the shared device")
    check(await code(f"/s/{token}/ws/emulator-5556") == 404 and await code("/s/not-a-token") == 404, "other devices and bad tokens refused")
    tun = {"Cf-Connecting-Ip": "203.0.113.9"}
    check(await code("/", tun) == 404 and await code("/api/devices", tun) == 404 and await code(f"/s/{token}", tun) == 200,
          "through a tunnel only the share page is reachable")
    check(await code("/api/devices") == 200, "the dashboard still works locally")
    await M.stop_sharing()
    check(await code(f"/s/{token}") == 404, "stop_sharing ends links")
    await runner.cleanup()

    # ---- 10. Linear bugs (fake Linear API)
    seen = {}
    class L(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.setdefault("auth", self.headers.get("Authorization")); seen.setdefault("q", []).append(body)
            if "teams" in body["query"]:
                out = {"data": {"teams": {"nodes": [{"id": "team-1"}]}}}
            else:
                out = {"data": {"issueCreate": {"success": True, "issue": {"url": "https://linear.app/x/issue/ENG-7", "identifier": "ENG-7"}}}}
            data = json.dumps(out).encode(); self.send_response(200); self.end_headers(); self.wfile.write(data)
    lp = free_port()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", lp), L)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ.update(INFINITEBUILD_LINEAR_API=f"http://127.0.0.1:{lp}", LINEAR_API_KEY="lin_test")
    from infinitebuild.images import save_config
    save_config(**{"bugs.linear_team": "ENG"})
    crash_run = next(p for p in (W / "runs").iterdir() if p.is_dir() and p.name.endswith("crash"))
    r = await M.file_bug(str(crash_run), "emulator-5556", to="linear")
    issue = seen["q"][-1]["variables"]["i"]
    check("https://linear.app/x/issue/ENG-7" in r and issue["teamId"] == "team-1" and "shawarma" in issue["title"]
          and seen["auth"] == "lin_test", "file_bug creates a Linear issue")
    srv.shutdown()

    # ---- 10b. plain words: devices and tests
    await M.set_screen("emulator-5556", "tablet")
    await M.set_screen("emulator-5554", "phone")
    check([x.serial for x in await fleet.devices("the tablet")] == ["emulator-5556"], "'the tablet' finds the tablet")
    check(len(await fleet.devices("my emulator")) == 2 and [x.serial for x in await fleet.devices("phone")] == ["emulator-5554"],
          "'my emulator' means the Android devices; 'phone' the phone")
    try:
        await fleet.devices("kitchen display")
        check(False, "kds")
    except ValueError as e:
        check('no kitchen display is running' in str(e) and 'fleet_up("kds:1")' in str(e), "says what to start when none is running")
    out = (await M.test("pin", "tablet", str(P)))[0]
    check(out.startswith("Ran 1 test(s) matching \"pin\" on 1 device(s) (emulator-5556)") and "✅" in out,
          "test('pin', 'tablet') runs that test on the tablet")
    out = (await M.test("payments", "", str(P)))[0]
    check("tagged payments" in out and "Ran 2 test(s)" in out, "a tag in plain words picks the tagged tests")
    out = (await M.test("refund screen", "emulator", str(P)))[0]
    check("no saved test matches" in out and "orders" in out and "snapshot" in out, "no match: lists saved tests and how to test it anyway")
    started = {}
    real_up = M.fleet_up
    async def fake_up(mix="phone:1", url=None, backend=None):
        started["mix"] = mix
        await M.set_screen("emulator-5554", "kds")
        return "kds: started 1/1"
    M.fleet_up = fake_up
    out = (await M.test("pin", "kitchen display", str(P)))[0]
    M.fleet_up = real_up
    check(started.get("mix") == "kds:1" and "started one (kds)" in out and "(emulator-5554)" in out,
          "no kitchen display running: test starts one and runs there")
    await M.set_screen("emulator-5554", "reset"); await M.set_screen("emulator-5556", "reset")

    # ---- 10c. real devices plugged in, and opening the dashboard inside Claude
    os.environ["FAKE_ADB_DEVICES"] = "emulator-5554,emulator-5556,R58N12ABCDE"
    from infinitebuild import realdev
    realdev._CACHE.clear()
    check([x.serial for x in await fleet.devices("all")] == ["emulator-5554", "emulator-5556"],
          "'all' leaves out the real phone someone is testing by hand")
    check(len(await fleet.devices("my emulator")) == 2, "'my emulator' leaves it out too")
    check([x.serial for x in await fleet.devices("my real phone")] == ["R58N12ABCDE"] and
          [x.serial for x in await fleet.devices("R58N12ABCDE")] == ["R58N12ABCDE"], "used when asked for by 'real' or by name")
    await M.label_device("R58N12ABCDE", "Jay's S23")
    check([x.serial for x in await fleet.devices("Jay's S23")] == ["R58N12ABCDE"], "or by the name you gave it")
    st = await M.fleet_status()
    check("REAL R58N12ABCDE  Samsung SM-S911B  Android 14  usb  battery 82%" in st, "device list marks it REAL with model and battery")
    r = await M.set_screen("R58N12ABCDE", "tablet")
    check("FAILED" in r and "real device" in r and fake("R58N12ABCDE").get("size") in (None, ""), "screen size isn't changed on a real phone")
    for what, coro in (("language", M.set_locale("R58N12ABCDE", "ar-AE")), ("airplane", M.network_cut("R58N12ABCDE"))):
        try:
            out = await coro
            check("real device" in out, f"{what} isn't changed on a real phone")
        except Exception as e:
            check("real device" in str(e), f"{what} isn't changed on a real phone")
    out = (await M.test("pin", "real phone", str(P)))[0]
    check("(R58N12ABCDE)" in out and "✅" in out, "test('pin', 'real phone') runs on the real phone")
    from infinitebuild.dashboard import start_dashboard
    port = free_port()
    import infinitebuild.share as share
    share.PORT = port
    os.environ["INFINITEBUILD_PORT"] = str(port)
    runner = await start_dashboard(port)
    def _req(path, headers=None):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", path, headers={"Cookie": "ib_local=" + __import__("infinitebuild.dashboard", fromlist=["x"]).local_key(), **(headers or {})})
        r = c.getresponse()
        return r.status, r.getheader("Set-Cookie") or "", r.getheader("Location") or "", r.read().decode()
    async def req(path, headers=None):
        return await asyncio.to_thread(_req, path, headers)
    code, _, _, body = await req("/api/devices")
    real = [d for d in json.loads(body) if d["real"]]
    check(len(json.loads(body)) == 3 and real and real[0]["model"] == "Samsung SM-S911B" and real[0]["battery"] == 82,
          "the dashboard shows the real phone with its model and battery")
    o = await M.open_dashboard("Jay's S23", only_device=True)
    check(f"http://localhost:{port}/?k=" in o and "device=R58N12ABCDE&view=device" in o,
          "open_dashboard gives a link straight to one device")
    html = (await req("/?device=R58N12ABCDE&view=device"))[3]
    check("classList.add('solo')" in html and "max-width: 980px" in html, "dashboard has a single-device view and fits a narrow panel")
    link = await M.remote_control_link(10, public=False)
    tok = link.split("/c/")[1].split()[0]
    tun = {"Cf-Connecting-Ip": "203.0.113.9"}
    code, cookie, loc, _ = await req(f"/c/{tok}", tun)
    check(code == 302 and f"ib_ctl={tok}" in cookie and loc == "/", "control link logs the browser in")
    check((await req("/api/devices", {**tun, "Cookie": f"ib_ctl={tok}"}))[0] == 200 and (await req("/api/devices", tun))[0] == 404,
          "through a tunnel, the full dashboard works only with the control link")
    await M.stop_sharing()
    check((await req("/api/devices", {**tun, "Cookie": f"ib_ctl={tok}"}))[0] == 404, "stopping ends control links too")
    await runner.cleanup()
    os.environ["FAKE_ADB_DEVICES"] = "emulator-5554,emulator-5556"
    os.environ.pop("INFINITEBUILD_PORT", None)

    # ---- 11. doctor, other AI tools, Claude Code ask rules
    doc = await M.doctor()
    check("Python" in doc and "Android devices: 2 running" in doc and "fix:" in doc, "doctor reports what's there and how to fix the rest")
    os.environ["INFINITEBUILD_CLIENT_HOME"] = str(W / "fakehome")
    fh = W / "fakehome"
    (fh / ".cursor").mkdir(parents=True); (fh / ".codex").mkdir()
    (fh / ".codex" / "config.toml").write_text('model = "o4"\n\n[mcp_servers.other]\ncommand = "x"\n')
    (fh / "Library/Application Support/Claude").mkdir(parents=True)
    (fh / "Library/Application Support/Claude/claude_desktop_config.json").write_text('{"mcpServers": {"keep": {"command": "y"}}}')
    from infinitebuild import clients
    out = clients.connect()
    cur = json.loads((fh / ".cursor/mcp.json").read_text())
    cx = (fh / ".codex/config.toml").read_text()
    cd = json.loads((fh / "Library/Application Support/Claude/claude_desktop_config.json").read_text())
    check(set(clients.detected()) == {"cursor", "codex", "claude-desktop"} and cur["mcpServers"]["infinitebuild"]["args"][-1] == "mcp",
          "connect finds Cursor, Codex and the Claude app and adds InfiniteBuild")
    check('model = "o4"' in cx and "[mcp_servers.other]" in cx and "[mcp_servers.infinitebuild]" in cx and "keep" in cd["mcpServers"],
          "their other settings are kept")
    check("already connected" in clients.connect(["codex"]) and cx.count("[mcp_servers.infinitebuild]") == 1, "connecting twice changes nothing")
    clients.disconnect_one("codex")
    check("infinitebuild" not in (fh / ".codex/config.toml").read_text() and "[mcp_servers.other]" in (fh / ".codex/config.toml").read_text(),
          "disconnect removes only InfiniteBuild")
    bin_dir = W / "bin"; bin_dir.mkdir()
    (bin_dir / "claude").write_text("#!/bin/bash\nexit 0\n"); (bin_dir / "claude").chmod(0o755)
    os.environ["PATH"] = f"{bin_dir}:{os.environ['PATH']}"; os.environ["CLAUDE_CONFIG_DIR"] = str(W / "cc")
    from infinitebuild import claude_code
    claude_code.connect(approve="all", scope="user")
    cs = json.loads((W / "cc/settings.json").read_text())["permissions"]
    check("mcp__plugin_infinitebuild_infinitebuild__*" in cs["allow"] and "mcp__plugin_infinitebuild_infinitebuild__file_bug" in cs["ask"]
          and "mcp__plugin_infinitebuild_infinitebuild__share_link" in cs["ask"]
          and "mcp__plugin_infinitebuild_infinitebuild__remote_control_link" in cs["ask"],
          "even with --approve all, Claude Code still asks before filing bugs, sharing or making a control link")

asyncio.run(main())

# ---- 12. MCP over HTTP needs the token
port = free_port()
proc = subprocess.Popen([sys.executable, "-m", "infinitebuild", "mcp", "--http", "--port", str(port), "--token", "s3cret-token"],
                        cwd=str(Path(__file__).resolve().parents[1]), stderr=subprocess.PIPE, stdout=subprocess.DEVNULL,
                        env={**os.environ, "INFINITEBUILD_DASHBOARD": "0"})
try:
    for _ in range(60):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close(); break
        except OSError:
            time.sleep(0.25)
    init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18",
                       "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}).encode()
    def post(token):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if token:
            h["Authorization"] = f"Bearer {token}"
        try:
            with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=init, headers=h), timeout=10) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, ""
    check(post(None)[0] == 401 and post("wrong")[0] == 401, "MCP over HTTP refuses requests without the right token")
    code, body = post("s3cret-token")
    check(code == 200 and "infinitebuild" in body.lower() and "serverInfo" in body, "MCP over HTTP works with the token")
finally:
    proc.terminate()
print(f"\nALL {n} WAVE CHECKS PASSED")
