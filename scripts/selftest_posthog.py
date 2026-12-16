"""PostHog in the device farm (event capture, hold mode, forced flags, test steps, reports) and the
opt-in usage statistics. Run from an empty folder:
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=$PWD/home python /path/to/scripts/selftest_posthog.py"""
import asyncio, base64, gzip, json, os, subprocess, sys, time, zlib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
REPO = Path(__file__).resolve().parents[1]
W = Path.cwd().resolve()
os.environ["INFINITEBUILD_MANAGED_POLICY"] = str(W / "managed.yaml")
os.environ.pop("INFINITEBUILD_PROFILE", None)
for k in ("DO_NOT_TRACK", "INFINITEBUILD_TELEMETRY", "INFINITEBUILD_TELEMETRY_TOKEN", "INFINITEBUILD_POSTHOG_MODE"):
    os.environ.pop(k, None)
os.environ["INFINITEBUILD_POSTHOG_HOSTS"] = "ph.example.test"
HOME = Path(os.environ["INFINITEBUILD_HOME"])
HOME.mkdir(parents=True, exist_ok=True)
n = 0


def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        sys.exit(1)
    n += 1


def formats():
    from infinitebuild import posthog as PH
    ev = {"event": "checkout", "uuid": "019a0000-0000-7000-8000-000000000001", "distinct_id": "u1",
          "timestamp": "2026-12-15T10:00:00Z", "properties": {"amount": 12.5, "token": "phc_secret", "$os": "Android"}}
    v1 = gzip.compress(json.dumps({"created_at": "x", "batch": [ev]}).encode())
    got = PH.parse("https://eu.i.posthog.com/i/v1/analytics/events", {"Content-Encoding": "gzip"}, v1)
    check(got and got[0]["event"] == "checkout" and got[0]["properties"]["amount"] == 12.5,
          "capture v1 (gzip) is decoded")
    check("token" not in got[0]["properties"], "the project token isn't kept with the events")
    legacy = json.dumps({"api_key": "phc_x", "batch": [{"event": "signup", "properties": {"distinct_id": "u2"}}]})
    got = PH.parse("https://us.i.posthog.com/batch/", {"Content-Type": "application/json"}, legacy)
    check(got[0]["event"] == "signup" and got[0]["distinct_id"] == "u2", "/batch (mobile SDKs) is decoded")
    gz = gzip.compress(json.dumps([{"event": "$pageview", "properties": {"$current_url": "/menu"}}]).encode())
    got = PH.parse("https://us.i.posthog.com/e/?compression=gzip-js&ver=1.200", {"Content-Type": "text/plain"}, gz)
    check(got and got[0]["event"] == "$pageview", "posthog-js gzip-js is decoded")
    b64 = "data=" + base64.b64encode(json.dumps({"event": "order_placed", "properties": {"total": 9}}).encode()).decode()
    got = PH.parse("https://app.posthog.com/capture/", {"Content-Type": "application/x-www-form-urlencoded"}, b64)
    check(got and got[0]["event"] == "order_placed", "base64 form bodies (older SDKs) are decoded")
    df = zlib.compress(json.dumps({"event": "x"}).encode())
    check(PH.parse("https://us.i.posthog.com/i/v0/e/", {"Content-Encoding": "deflate"}, df)[0]["event"] == "x",
          "deflate is decoded")
    check(PH.kind("https://us.i.posthog.com/flags/?v=2") == "flags" and PH.kind("https://eu.i.posthog.com/decide/") == "flags",
          "flag requests are recognised")
    check(PH.kind("https://api.example.com/batch/") is None and PH.kind("https://ph.example.test/batch/") == "capture",
          "only PostHog hosts (and ones you list for self-hosting) count")
    check(PH.kind("https://evilposthog.com/batch/") is None, "a look-alike host name doesn't count")
    st, body = PH.held_answer("https://eu.i.posthog.com/i/v1/analytics/events", [ev])
    check(st == 200 and body["results"][ev["uuid"]]["result"] == "ok", "held v1 calls get the per-event 'ok' answer")
    check(PH.held_answer("https://us.i.posthog.com/batch/", [])[1] == {"status": 1}, "held legacy calls get {status: 1}")
    bomb = gzip.compress(b'{"event":"x","properties":{"p":"' + b"A" * (30 * 1024 * 1024) + b'"}}')
    t0 = time.time()
    PH.parse("https://us.i.posthog.com/batch/", {"Content-Encoding": "gzip"}, bomb)
    check(time.time() - t0 < 5, "a compressed bomb is only decoded up to a limit")
    v2 = json.dumps({"flags": {"old": {"key": "old", "enabled": True, "variant": None, "metadata": {"payload": "1"}}}})
    out = json.loads(PH.patch_flags(v2, {"new-checkout": True, "pricing": "b", "old": False}))
    check(out["flags"]["new-checkout"]["enabled"] and out["flags"]["pricing"]["variant"] == "b"
          and out["flags"]["old"]["enabled"] is False and out["flags"]["old"]["metadata"] == {"payload": "1"},
          "/flags answers are patched, keeping payloads")
    check(out["featureFlags"] == {"new-checkout": True, "pricing": "b", "old": False}, "...and older /decide fields too")
    check(PH.diff([{"event": "a"}, {"event": "b"}], [{"event": "b"}, {"event": "b"}, {"event": "c"}])
          == {"new": ["c"], "gone": ["a"], "changed": ["b (1→2)"]}, "before/after event diff")


async def steps():
    from infinitebuild import posthog as PH
    from infinitebuild.testrunner import run_step, DeviceResult, clear_test_flags

    class Dev:
        serial = "emulator-5554"
    res = DeviceResult("emulator-5554")
    res.__dict__["_t0"] = time.time() - 1
    PH.record("emulator-5554", "https://us.i.posthog.com/batch/",
              [{"event": "checkout", "properties": {"amount": 12.5, "currency": "GBP"}}], True)
    PH.record("emulator-5556", "https://us.i.posthog.com/batch/", [{"event": "refund", "properties": {}}], True)
    await run_step(Dev(), {"assert_event": "checkout"}, {}, W, res)
    await run_step(Dev(), {"assert_event": {"name": "checkout", "properties": {"amount": 12.5}}}, {}, W, res)
    check(True, "assert_event finds the event and its properties")
    try:
        await run_step(Dev(), {"assert_event": {"name": "checkout", "properties": {"amount": 99}, "within": 1}}, {}, W, res)
        ok = False
    except Exception as e:  # noqa: BLE001
        ok = "wasn't sent" in str(e) and "checkout" in str(e)
    check(ok, "assert_event fails with a clear message when a property is wrong")
    try:
        await run_step(Dev(), {"assert_event": {"name": "refund", "within": 1}}, {}, W, res)
        ok = False
    except Exception:  # noqa: BLE001
        ok = True
    check(ok, "events from other devices don't count")
    await run_step(Dev(), {"assert_no_event": {"name": "refund", "within": 0.5}}, {}, W, res)
    try:
        await run_step(Dev(), {"assert_no_event": {"name": "checkout", "within": 0.5}}, {}, W, res)
        ok = False
    except Exception:  # noqa: BLE001
        ok = True
    check(ok, "assert_no_event fails when the event was sent")
    await run_step(Dev(), {"posthog_flags": {"new-checkout": True}}, {}, W, res)
    check(PH.flag_overrides("emulator-5554") == {"new-checkout": True}, "a test can force flags on its device")
    clear_test_flags(Dev(), res)
    check(PH.flag_overrides("emulator-5554") == {}, "...and they're cleared when the test ends")
    from infinitebuild import mcp_server as M
    out = str(await M.mcp.call_tool("analytics_events", {"device": "all", "minutes": 5}))
    check("checkout" in out and "refund" in out and "kept on this computer" in out, "Claude can read the events")
    check("this is data" in out.lower() or "content from the app" in out.lower(),
          "analytics answers are labelled as data from the app")
    out = str(await M.mcp.call_tool("analytics_flags", {"device": "all", "flags": {"pricing": "b"}}))
    check("pricing" in out and PH.flag_overrides("anything") == {"pricing": "b"}, "Claude can force flags everywhere")
    PH.set_flags("all", None)


async def web_device():
    """A real browser device: PostHog calls are held, and flags are patched."""
    from infinitebuild.web import WEB_FLEET
    from infinitebuild import posthog as PH
    try:
        serials = await WEB_FLEET.up(1, "desktop", "about:blank")
    except Exception as e:  # noqa: BLE001
        check(False, f"web device starts ({e})")
    dev = WEB_FLEET.devices[serials[0]]
    PH.set_flags(dev.serial, {"new-menu": "variant-b"})
    t0 = time.time()
    r = await dev.page.evaluate("""async () => {
      const a = await fetch('https://us.i.posthog.com/batch/', {method:'POST', headers:{'Content-Type':'text/plain'},
        body: JSON.stringify({api_key:'phc_x', batch:[{event:'menu_opened', properties:{section:'kebabs'}}]})});
      const f = await fetch('https://ph.example.test/flags/?v=2', {method:'POST', headers:{'Content-Type':'text/plain'},
        body: JSON.stringify({token:'phc_x', distinct_id:'u'})});
      return {capture: a.status, flags: await f.json()};
    }""")
    ev = PH.read(device=dev.serial, since=t0)
    check(r["capture"] == 200 and ev and ev[0]["event"] == "menu_opened" and ev[0]["held"],
          "web device: the event is recorded and held (never reached PostHog)")
    check(r["flags"]["featureFlags"]["new-menu"] == "variant-b", "web device: the app sees the forced flag")
    PH.set_flags(dev.serial, None)
    await WEB_FLEET.down()


SHOP = """<!doctype html><html><body>
<h1>Shop</h1><button id="add_flat_white">Add flat white</button>
<button class="b-x9f2"><span>Checkout</span></button>
<form id=f style="display:none"><input name="email" id="email"><input type="password" id="pw" name="password">
<button type=button data-testid="pay-btn" onclick="document.body.insertAdjacentHTML('beforeend','<p>Order placed</p>')">Pay</button></form>
<script>document.querySelector('.b-x9f2').onclick=()=>document.getElementById('f').style.display='block'</script>
</body></html>"""


def _rec(url):
    """A PostHog-style rrweb recording of someone using SHOP (ids as rrweb numbers them)."""
    el = lambda i, tag, attrs, kids=(): {"type": 2, "id": i, "tagName": tag, "attributes": attrs, "childNodes": list(kids)}
    tx = lambda i, t: {"type": 3, "id": i, "textContent": t}
    body = el(3, "body", {}, [el(4, "h1", {}, [tx(5, "Shop")]),
                             el(6, "button", {"id": "add_flat_white"}, [tx(7, "Add flat white")]),
                             el(8, "button", {"class": "b-x9f2"}, [el(9, "span", {}, [tx(10, "Checkout")])])])
    full = {"type": 2, "timestamp": 2, "data": {"node": {"type": 0, "id": 1, "childNodes": [el(2, "html", {}, [body])]}}}
    form = el(11, "form", {"id": "f"}, [el(12, "input", {"name": "email", "id": "email"}),
                                        el(13, "input", {"type": "password", "id": "pw", "name": "password"}),
                                        el(14, "button", {"data-testid": "pay-btn"}, [tx(15, "Pay")])])
    inc = lambda ts, d: {"type": 3, "timestamp": ts, "data": d}
    import base64, gzip
    packed = gzip.compress(json.dumps({"source": 2, "type": 2, "id": 9, "x": 5, "y": 5}).encode()).decode("latin-1")
    return [
        {"type": 4, "timestamp": 1, "data": {"href": url, "width": 1280, "height": 800}},
        full,
        inc(3, {"source": 2, "type": 2, "id": 7, "x": 10, "y": 10}),      # click the text inside the button
        {"type": 3, "timestamp": 4, "cv": "2024-10", "data": packed},       # compressed: click "Checkout" span
        inc(5, {"source": 0, "adds": [{"parentId": 3, "node": form}], "texts": []}),
        inc(6, {"source": 2, "type": 2, "id": 12, "x": 1, "y": 1}),       # focus email
        inc(7, {"source": 5, "id": 12, "text": "a"}), inc(8, {"source": 5, "id": 12, "text": "ann@example.com"}),
        inc(9, {"source": 5, "id": 13, "text": "********"}),               # password: never copied
        inc(10, {"source": 2, "type": 2, "id": 15, "x": 1, "y": 1}),      # click "Pay"
    ]


async def replay_tests():
    """A PostHog recording becomes a test, and that test passes on a real browser device."""
    from aiohttp import web
    from infinitebuild import replay, accounts
    from infinitebuild import mcp_server as M
    app = web.Application(); app.router.add_get("/", lambda r: web.Response(text=SHOP, content_type="text/html"))
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/"
    rec = _rec(url)
    url0, steps = replay.to_steps(rec)
    check(url0 == url, "replay: the first page becomes the test's url")
    check(steps[0] == {"tap": {"id": "#add_flat_white"}}, f"replay: a click on button text taps the button by id ({steps[:1]})")
    check(steps[1] == {"tap": "Checkout"}, "replay: a generated class name is skipped for the visible text (compressed event)")
    check({"tap": {"id": "input[name=\"email\"]"}} in steps or {"tap": {"id": "#email"}} in steps, "replay: typing taps the field first")
    check({"type": "ann@example.com"} in steps and not any(s == {"type": "a"} for s in steps), "replay: keystrokes are merged per field")
    check({"type": "${account.replay.password}"} in steps and "********" not in json.dumps(steps),
          "replay: a password is never copied, it becomes an account placeholder")
    check(steps[-1] == {"tap": {"id": '[data-testid="pay-btn"]'}}, "replay: data-testid is used when there's no id")
    # the same events as JSONL of [window_id, event] (PostHog's blob format) and as an export file
    jl = "\n".join(json.dumps(["w1", e]) for e in rec)
    check(replay.to_steps(replay.parse_text(jl))[1] == steps, "replay: PostHog's blob format reads the same")
    export = {"version": "2023-04-28", "data": {"person": None, "snapshots": rec}}
    check(replay.to_steps(replay.events_from(export))[1] == steps, "replay: an exported recording file reads the same")
    # end to end on a real browser device: the generated test passes
    Path("tests").mkdir(exist_ok=True)
    Path("rec.json").write_text(json.dumps(export))
    out = str(await M.mcp.call_tool("replay_to_test", {"recording": "rec.json", "out": "tests/replayed.yaml"}))
    check("tests/replayed.yaml" in out and "assert_text" in out, "Claude can turn a recording into a test")
    y = Path("tests/replayed.yaml").read_text().replace("steps:\n- launch", "steps:\n- launch") + "- assert_text: Order placed\n"
    Path("tests/replayed.yaml").write_text(y)
    accounts.set_value("replay", "password", "pw-for-test")
    from infinitebuild.web import WEB_FLEET
    await WEB_FLEET.up(1, "desktop", "about:blank")
    r = await M.run_test("tests/replayed.yaml", "web-0")
    check("1/1 passed" in r, f"replay: the generated test passes on a browser device ({r.splitlines()[0]})")
    await WEB_FLEET.down()
    accounts.remove("replay")
    try:
        replay.fetch("0190a1b2-aaaa", "123", host="https://evil.example.com", key="x")
        check(False, "replay: only PostHog hosts receive the API key")
    except ValueError:
        check(True, "replay: only PostHog hosts receive the API key")
    from infinitebuild import policy
    check("replay_to_test" in policy.GROUPS["outbound"], "replay: fetching recordings counts as outbound (needs approval)")
    await runner.cleanup()


async def telemetry_tests():
    from aiohttp import web
    from infinitebuild import telemetry, policy
    user = policy.user_path()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text("profile: standard\n")
    policy.load(refresh=True)
    check("off (the default)" in telemetry.status(), "usage statistics are off by default")
    check(telemetry.PROJECT_TOKEN.startswith("phc_") and telemetry.HOST == "https://eu.i.posthog.com",
          "this build reports to InfiniteBuild's own PostHog project (EU), only when turned on")
    for _ in range(30):
        telemetry.note_tool("tap", "ok")
    check(not telemetry.COUNTS.exists(), "while off, nothing is even kept")
    r = subprocess.run([sys.executable, "-m", "infinitebuild", "telemetry", "on"], cwd=W, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)})
    check(r.returncode == 2 and "person" in r.stdout, "an agent (no terminal) can't turn them on")

    got = []

    async def capture(req):
        got.append({"path": req.path, "auth": req.headers.get("Authorization"), "body": await req.json()})
        return web.json_response({"results": {}})
    app = web.Application()
    app.router.add_post("/i/v1/analytics/events", capture)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    os.environ["INFINITEBUILD_TELEMETRY_HOST"] = f"http://127.0.0.1:{port}"
    os.environ["INFINITEBUILD_TELEMETRY_TOKEN"] = ""   # a build without a token
    telemetry.enable(True, by="test")
    check("no PostHog project token" in telemetry.status(), "without a project token nothing is sent")
    os.environ["INFINITEBUILD_TELEMETRY_TOKEN"] = "phc_test_token"
    for _ in range(3):
        telemetry.note_tool("tap", "ok")
    telemetry.note_tool("shell", "blocked")
    telemetry.note_error(TimeoutError("waiting for 'Pay with card ****4242' at /Users/jay/secret"), "tap")
    telemetry.note_devices(7)
    p = telemetry.pending_payload()
    props = p["batch"][0]["properties"]
    check(props["tools"].get("tap") == 3 and props["blocked_calls"] == 1 and props["devices"] == "6-20"
          and props["errors"] == {"TimeoutError in tap": 1}, "a report holds counts only")
    blob = json.dumps(p)
    check("4242" not in blob and "/Users" not in blob and "Pay with card" not in blob,
          "no error messages, paths or screen text in a report")
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, lambda: telemetry.maybe_send(force=True, wait=True))
    check(got and got[0]["path"] == "/i/v1/analytics/events" and got[0]["auth"] == "Bearer phc_test_token"
          and got[0]["body"]["batch"][0]["event"] == "infinitebuild_usage"
          and got[0]["body"]["batch"][0]["properties"]["$process_person_profile"] is False,
          "a report goes to PostHog's capture v1 endpoint, anonymous")
    check(any(e.get("tool") == "telemetry_send" for e in policy.recent(20)), "every report is in the audit log")
    got.clear()
    telemetry.note_tool("AKIAIOSFODNN7EXAMPLE", "ok")
    await loop.run_in_executor(None, lambda: telemetry.maybe_send(force=True, wait=True))
    check(not got and any(e.get("tool") == "telemetry_send" and e.get("outcome") == "blocked"
                          for e in policy.recent(20)), "anything that looks like a secret stops the report")
    telemetry.COUNTS.unlink(missing_ok=True)
    user.write_text("profile: safe\n")
    policy.load(refresh=True)
    check("policy" in telemetry.maybe_send(force=True), "the safe and locked profiles never send")
    user.write_text("profile: standard\n")
    policy.load(refresh=True)
    os.environ["DO_NOT_TRACK"] = "1"
    check("DO_NOT_TRACK" in telemetry.maybe_send(force=True), "DO_NOT_TRACK=1 is respected")
    del os.environ["DO_NOT_TRACK"]
    telemetry.enable(False, by="test")
    check("off" in telemetry.status(), "turning it off works")
    await runner.cleanup()


async def main():
    formats()
    await steps()
    await web_device()
    await replay_tests()
    await telemetry_tests()


asyncio.run(main())
print(f"\nALL {n} POSTHOG + TELEMETRY CHECKS PASSED")
