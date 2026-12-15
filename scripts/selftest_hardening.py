"""Regression tests for the findings of the full security audit (0.8.0). Each check is an attack
that used to work. Run from an empty folder:
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=$PWD/home python /path/to/scripts/selftest_hardening.py"""
import asyncio, hashlib, hmac, json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
W = Path.cwd().resolve()
os.environ["INFINITEBUILD_MANAGED_POLICY"] = str(W / "managed.yaml")
os.environ.pop("INFINITEBUILD_PROFILE", None)
HOME = Path(os.environ["INFINITEBUILD_HOME"])
HOME.mkdir(parents=True, exist_ok=True)
n = 0


def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        sys.exit(1)
    n += 1


def raises(fn, *a, exc=Exception, **k) -> bool:
    try:
        fn(*a, **k)
    except exc:
        return True
    return False


async def araises(coro, exc=Exception) -> bool:
    try:
        await coro
    except exc:
        return True
    return False


async def dashboard_tests():
    from aiohttp.test_utils import TestClient, TestServer
    from infinitebuild import dashboard
    L = {"Host": "127.0.0.1:8787"}
    async with TestClient(TestServer(dashboard.make_app())) as c:
        r = await c.get("/api/devices", headers=L)
        check(r.status == 401, "dashboard: an app inside an emulator (no key) can't use the API")
        r = await c.get("/", headers=L)
        check(r.status == 401 and "Open InfiniteBuild from the app" in await r.text(),
              "dashboard: a plain localhost link shows how to open it, not the controls")
        r = await c.get("/?k=wrong", headers=L, allow_redirects=False)
        check(r.status == 401, "dashboard: a wrong key gets nothing")
        r = await c.get(f"/?k={dashboard.local_key()}&device=emulator-5554", headers=L, allow_redirects=False)
        check(r.status == 302 and "ib_local" in r.headers.get("Set-Cookie", "") and
              r.headers.get("Location") == "/?device=emulator-5554" and "HttpOnly" in r.headers["Set-Cookie"],
              "dashboard: the key from the app becomes a private cookie and leaves the address bar")
        nonce = "abc123"
        r = await c.get(f"/health?nonce={nonce}", headers=L)
        want = hmac.new(dashboard.local_key().encode(), nonce.encode(), "sha256").hexdigest()
        check(r.headers.get("X-IB-Proof") == want, "dashboard proves it's ours (the Mac app checks before opening it)")
    key = {"ib_local": dashboard.local_key()}
    async with TestClient(TestServer(dashboard.make_app()), cookies=key) as c:
        O = {**L, "Origin": "http://127.0.0.1:8787"}
        r = await c.post("/api/action", headers=O, json={"type": "url", "serials": ["emulator-5554"],
                                                         "url": "x' ; reboot ; '"})
        body = await r.json()
        check(body.get("errors"), "dashboard: a link can't break out into the device shell")
        dashboard._recording.update({"serial": "emulator-5554", "steps": []})
        r = await c.post("/api/record/stop", headers=O, json={"name": "../../evil"})
        check(r.status == 400, "dashboard: a recorded test can't be saved outside tests/")
        dashboard._recording.clear()
        r = await c.post("/api/label", headers={**O, "Content-Type": "application/json"},
                         data=b"x" * (9 * 1024 * 1024))
        check(r.status in (400, 413), f"dashboard: huge request bodies are refused ({r.status})")
    perm = (HOME / "dashboard.key").stat().st_mode & 0o777
    check(perm == 0o600, "the dashboard key is readable only by you")


async def main():
    from infinitebuild import (accounts, dashboard, dlp, history, policy, printer, server, tokens, visual,
                               network)
    from infinitebuild.device import Device
    from infinitebuild.web import check_url
    user = policy.user_path()

    def setu(text):
        user.parent.mkdir(parents=True, exist_ok=True)
        user.write_text(text)
        policy._calls.clear()
        return policy.load(refresh=True)
    setu("profile: standard\n")

    await dashboard_tests()

    # ---- secrets in steps
    os.environ["INFINITEBUILD_SERVER_TOKEN"] = "s3cr3t-" + "x" * 30
    os.environ["STAGING_URL"] = "https://staging.example"
    os.environ["MY_API_KEY"] = "k"
    check(raises(accounts.resolve, "https://evil/?t=${env.INFINITEBUILD_SERVER_TOKEN}", exc=KeyError),
          "steps can't read InfiniteBuild's own secrets with ${env.*}")
    check(raises(accounts.resolve, "${env.MY_API_KEY}", exc=KeyError), "steps can't read secret-looking variables")
    check(accounts.resolve("${env.STAGING_URL}/login") == "https://staging.example/login",
          "ordinary variables (a staging URL) still work")
    os.environ["INFINITEBUILD_STEP_ENV"] = "MY_API_KEY"
    check(accounts.resolve("${env.MY_API_KEY}") == "k", "the operator can allow a named variable")
    del os.environ["INFINITEBUILD_STEP_ENV"]

    # ---- scopes
    check(policy.tool_scope("remote_control_link") == "admin", "a full-control link needs an admin token")
    check(policy.tool_scope("freeze_agents") == "control", "a look-only token can't stop everyone's agents")
    tok = policy.CALLER_SCOPE.set("control")
    try:
        check("needs 'admin'" in (policy.denied("remote_control_link", {"public": False}) or ""),
              "a control token is refused a control link")
    finally:
        policy.CALLER_SCOPE.reset(tok)

    # ---- shell steps and the locked profile
    setu("profile: locked\n")
    from infinitebuild.testrunner import run_step, DeviceResult

    class Dev:
        serial = "emulator-5554"
        async def shell(self, cmd, timeout=60):
            raise AssertionError("ran")
    check(await araises(run_step(Dev(), {"shell": "id"}, {}, W, DeviceResult("emulator-5554")), PermissionError),
          "a `shell` step is refused where the shell tool is (locked profile)")
    check("host" in (policy.denied("shell", {"device": "ios-ABCD"}) or ""), "an iOS simulator shell counts as a host command")
    setu("profile: standard\nrequire_approval: [real_devices]\n")
    pol = policy.load(refresh=True)
    check(policy.needs_approval("tap", {"device": "R58N12ABCDE"}, pol), "a real phone named by serial needs approval")
    check(policy.needs_approval("tap", {"device": "my physical phone"}, pol), "...or called 'physical'")
    check(not policy.needs_approval("tap", {"device": "emulator-5554"}, pol), "emulators don't")
    setu("profile: standard\n")

    # ---- project confinement
    proj = W / "proj"
    proj.mkdir(exist_ok=True)
    setu(f"profile: standard\nprojects: ['{proj}']\n")
    old = os.getcwd()
    os.chdir(proj)
    try:
        check("outside" in (policy.denied("test", {"project": "../secret-repo"}) or ""),
              "a relative ../ project is checked like an absolute one")
        check("outside" in (policy.denied("record_video", {"out_path": "/tmp/x.mp4"}) or ""),
              "output paths are checked too")
        check(raises(policy.safe_output, str(HOME / "audit.log"), "recordings", exc=PermissionError),
              "tools can't write into InfiniteBuild's settings (audit log, tokens)")
        check(policy.safe_output("recordings/a.mp4", "recordings") == proj / "recordings" / "a.mp4",
              "output inside the project is fine")
    finally:
        os.chdir(old)
    setu("profile: standard\n")

    # ---- device shell quoting
    d = Device("emulator-5554")
    check(await araises(d.key("HOME; reboot"), ValueError), "a key name can't carry a shell command")
    check(await araises(d.logs(None, 10, "V; reboot"), ValueError), "a log level can't carry a shell command")

    # ---- web devices
    check(raises(check_url, "file:///etc/passwd", exc=ValueError) and raises(check_url, "chrome://settings"),
          "web devices refuse file:// and other non-web addresses")
    check(not raises(check_url, "https://example.com"), "web pages still open")
    from infinitebuild import web
    check(web._ignore_tls() is False, "web devices check HTTPS certificates by default")

    # ---- DLP
    big = "x" * 3_000_000 + " AKIAIOSFODNN7EXAMPLE "
    check(any(f["kind"] == "aws-access-key" for f in dlp.scan(big, extra_secrets=[])),
          "the data-loss check sees secrets past the first 2 MB")
    check(dlp.scan({"note": 'quote"' + "4111 1111 1111 1111"}, extra_secrets=[]),
          "...and inside structured arguments")
    check(dlp.scan("0000 4111 1111 1111 1111", extra_secrets=[]), "...and a card number with extra digits around it")
    three = " ".join(["4111 1111 1111 1111"] * 3)
    check("4111" not in dlp.redact(three), "...and card numbers written one after another")

    # ---- tokens: a revoke sticks
    t = tokens.create("leaky", "control", "1h")
    check(tokens.check(t)[0] == "control", "token works")
    tokens.revoke("leaky")
    check(tokens.check(t)[0] is None, "a revoked token stays revoked (no stale rewrite)")

    # ---- audit chain
    policy.audit({"via": "test", "tool": "a", "outcome": "ok"})
    policy.audit({"via": "test", "tool": "b", "outcome": "ok"})
    p = policy.audit_path()
    lines = p.read_text().splitlines()
    p.write_text("\n".join(lines[:-2] + [json.dumps({"via": "x", "tool": "covered"}), lines[-1]]) + "\n")
    check(not policy.verify_audit()[0], "removing an audit entry and patching in an unchained line is caught")
    p.unlink()

    # ---- history: commit values come from a file in the repository
    hist = W / "hist"
    hist.mkdir(exist_ok=True)
    rows = [{"time": 1, "test": "t.yaml", "device": "e", "passed": True, "flaky": False, "error": "",
             "commit": "--output=/tmp/pwn", "dirty": False, "subject": ""},
            {"time": 2, "test": "t.yaml", "device": "e", "passed": False, "flaky": False, "error": "x",
             "commit": "abc1234", "dirty": False, "subject": ""}]
    (hist / ".infinitebuild-history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    out = history.breaking_change(hist, "t")
    check("don't look like commit ids" in out, "history: a commit value from the repo can't become a git option")

    # ---- names and paths
    check(raises(visual.approve, "/home/x/server_token", "../../x", exc=ValueError),
          "visual approve can't copy any file or write outside baselines")
    check(raises(network.check_pattern, "(a+)+$", exc=ValueError), "mock patterns that can hang the proxy are refused")
    from infinitebuild.agent import bug_hunt
    check(await araises(bug_hunt("../../etc", []), ValueError), "bug_hunt only takes package names")

    # ---- printer: a tiny job can't make a giant image or fill the disk
    pr = printer.Parser("t", reply=lambda b: None)
    t0 = time.time()
    rs = pr.feed(b"\x1bd\xff" * 2000 + b"\x1d!\x77" + b"A" * 50000 + b"\n\x1bi") + pr.close()
    sizes = [printer.render(r).size for r in rs]
    check(all(h <= 60000 for _, h in sizes) and time.time() - t0 < 10, f"printer output is bounded ({sizes})")
    pr = printer.Parser("t", reply=lambda b: None)
    check(pr.feed(b"\x1dv0\x00\xff\xff\xff\xff" + b"\x00" * (5 * 1024 * 1024)) is not None and len(pr.buf) == 0,
          "printer drops a job that claims gigabytes")

    # ---- server: control tokens, webhooks, files
    from aiohttp.test_utils import TestClient, TestServer
    ctl = tokens.create("ctl", "control", "1h")
    os.environ["INFINITEBUILD_AUTOPILOT"] = "echo {prompt}"
    async with TestClient(TestServer(server.make_app("A" * 40))) as c:
        H = {"Authorization": f"Bearer {ctl}"}
        r = await c.post("/api/v1/tickets", json={"text": "x", "autopilot": True}, headers=H)
        body = await r.json()
        check("admin" in str(body.get("autopilot", "")), "a control token can't start the autopilot agent")
        tid = body["ticket"]["id"]
        r = await c.post(f"/api/v1/tickets/{tid}/look", json={"steps": str(HOME / "server_token")}, headers=H)
        check(r.status == 400, "ticket steps can't be a file path on the server")
        # artifact path in ticket.json
        from infinitebuild import loop
        tk = loop.get(tid)
        tk["checks"] = [{"report": str(HOME / "tokens.json"), "pr": "/etc/passwd", "junit": "/etc/passwd"}]
        loop.save(tk)
        r = await c.get(f"/api/v1/tickets/{tid}/report", headers=H)
        check(r.status == 404, "a report path outside the ticket's folder isn't served")
        os.environ["INFINITEBUILD_WEBHOOK_SECRET"] = "whs"
        ev = {"action": "labeled", "label": {"name": "infinitebuild"}, "sender": {"login": "stranger"},
              "issue": {"title": "x", "body": "y", "labels": [{"name": "infinitebuild"}], "author_association": "NONE",
                        "user": {"login": "stranger"}, "html_url": "https://github.com/a/b/issues/9", "number": 9}}
        raw = json.dumps(ev).encode()
        sig = "sha256=" + hmac.new(b"whs", raw, hashlib.sha256).hexdigest()
        r = await c.post("/hooks/github", data=raw, headers={"X-GitHub-Event": "issues", "X-Hub-Signature-256": sig,
                                                             "X-GitHub-Delivery": "d1"})
        check("ignored" in await r.json(), "webhook: an outsider labelling their own issue isn't trusted")
    os.environ.pop("INFINITEBUILD_AUTOPILOT", None)
    from infinitebuild.loop import _gh_issue
    check(raises(_gh_issue, "https://github.com/someone-else/private/issues/1", exc=ValueError),
          "a ticket source can't make the server read another repository's issues")

    # ---- login throttle per account
    th = dashboard.LOGINS
    for i in range(8):
        th.fail("user:jay")
    check(th.blocked("user:jay"), "password guesses are counted per account too")


def codex_check():
    import stat, subprocess
    bindir = W / "fakebin"
    bindir.mkdir(exist_ok=True)
    log = W / "codex.log"
    fake = bindir / "codex"
    fake.write_text(f"#!/bin/sh\necho \"$@\" >> {log}\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    r = subprocess.run([sys.executable, "-m", "infinitebuild", "connect-codex"], env=env, capture_output=True, text=True)
    calls = log.read_text().splitlines() if log.exists() else []
    check(r.returncode == 0 and any(c.startswith("mcp add infinitebuild -- ") and c.endswith("-I -m infinitebuild mcp")
                                    for c in calls), "connect-codex adds InfiniteBuild to Codex (isolated Python)")


asyncio.run(main())
codex_check()
print(f"\nALL {n} HARDENING CHECKS PASSED")
