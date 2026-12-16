"""The ticket loop and server mode, on the fake adb. Fake 'builds' are text files whose markers
change the app (see els() in fake_adb.py). Run from an empty folder:
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=$PWD/home python /path/to/scripts/selftest_loop.py"""
import asyncio, hashlib, hmac, json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("INFINITEBUILD_PRINTER", "0")
os.environ.setdefault("INFINITEBUILD_BT_PRINT", "0")
os.environ["INFINITEBUILD_LEASE_WAIT"] = "20"
W = Path.cwd().resolve()
n = 0


def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        sys.exit(1)
    n += 1


def apk(name, markers):
    p = W / f"{name}.apk"
    p.write_text(markers)
    return str(p)


APP = "com.platter.demo"
ORDERS = "[launch, {tap: Orders}, {assert_text: 'Order #1042'}]"
PAY = "[launch, {tap: Menu}, {tap: Shawarma}, {assert_text: 'Pay now'}]"


async def main():
    from infinitebuild import loop, fleet
    # an app project with an ordinary test, for regression tracking
    proj = W / "app"
    (proj / "tests").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "orders.yaml").write_text(
        f"name: Orders list\napp: {APP}\nsteps:\n  - launch\n  - tap: Orders\n  - assert_text: 'Order #1042'\n")
    (proj / "tests" / "menu.yaml").write_text(
        f"name: Menu\napp: {APP}\nsteps:\n  - launch\n  - tap: Menu\n  - assert_text: Falafel\n")
    subprocess.run(["git", "init", "-q"], cwd=proj)
    buggy = apk("buggy", "bug:orders-empty fix:shawarma")
    fixed = apk("fixed", "fix:shawarma")
    broke_other = apk("broke", "bug:shawarma-crash")   # fixes Orders, breaks Shawarma
    devs = await fleet.devices("all")
    check(len(devs) == 2, "two fake phones")

    # ---- 1. intake
    check(loop.classify("App crashes when I tap Pay") == "bug", "a crash report is a bug")
    check(loop.classify("Please add a dark theme option, as a user I want it") == "feature", "'please add' is a feature")
    check(loop.classify("x", ["enhancement"]) == "gap", "the 'enhancement' label means a gap in an existing feature")
    crit = loop.criteria("- [ ] Shows allergens on the menu\n- [x] Works offline\nGiven a menu\nThe total must include tax.")
    check(crit[:2] == ["Shows allergens on the menu", "Works offline"] and "Given a menu" in crit
          and any("must include tax" in c for c in crit), "acceptance criteria from checkboxes, Given/When/Then and 'must'")
    check(loop.screen_hints('Tap "Orders" then “Pay now”') == ["Orders", "Pay now"], "quoted screen texts")
    t = loop.open_ticket("Orders list is empty\nAfter tapping \"Orders\" the list is empty. Order #1042 should show.",
                         project=str(proj))
    check(t["kind"] == "bug" and t["status"] == "open" and t["hints"] == ["Orders"], "ticket opened as a bug")
    check(Path(t["folder"]).is_relative_to(proj / ".infinitebuild"), "a project's tickets live with the project")
    tid = t["id"]
    check(loop.folder(tid[-4:]) == Path(t["folder"]), "tickets can be named by the end of their id")

    # ---- 2. look ('before') on the buggy build
    text, jpg = await loop.look(tid, ORDERS, devs, app=APP, apk=buggy, hunt=False)
    t = loop.get(tid)
    check(t["status"] == "reproduced" and "Reproduced on 2 of 2" in text, "the bug reproduces on both phones")
    check(jpg and jpg[:2] == b"\xff\xd8", "look returns a screenshot of the failure")
    tf = proj / "tests" / "tickets" / f"{tid}.yaml"
    check(tf.exists() and "assert_text: 'Order #1042'" in tf.read_text() and "done when" in tf.read_text(),
          "the steps are saved as the ticket's test, with its criteria")
    b = t["before"]
    check(all(len(r["steps"]) == 3 and r["steps"][0]["shot"] for r in b["rows"]), "a screenshot after every step")
    check("Your orders" in b["rows"][0]["steps"][1]["texts"], "and the screen's text")
    check(b["suite"]["orders.yaml"]["emulator-5554"]["passed"] is False and
          b["suite"]["menu.yaml"]["emulator-5554"]["passed"] is True, "baseline of the other tests recorded")
    check("already failing before any change" in text, "look says which tests were already failing")

    # ---- 3. a fix that breaks something else is caught
    text, jpg, r = await loop.check(tid, devs, apk=broke_other, sweep=False)
    check(r["verdict"] == "PASS" and r["proven"], "the ticket itself passes with the second build")
    (proj / "tests" / "shawarma.yaml").write_text(
        f"name: Shawarma\napp: {APP}\nsteps:\n  - launch\n  - tap: Menu\n  - tap: Shawarma\n  - assert_text: Checkout\n")
    text, jpg, r = await loop.check(tid, devs, apk=broke_other, sweep=False)
    check(r["verdict"] == "FAIL" and r["regressions"] and all(g["new_test"] for g in r["regressions"]),
          "a test with no baseline that fails counts against the fix")
    # proper baseline: look again with the shawarma test present, then the crash is a regression
    await loop.look(tid, ORDERS, devs, app=APP, apk=buggy, hunt=False)
    text, jpg, r = await loop.check(tid, devs, apk=broke_other, sweep=False)
    regs = {(g["test"], g["serial"]) for g in r["regressions"]}
    check(("shawarma.yaml", "emulator-5554") in regs and ("shawarma.yaml", "emulator-5556") in regs,
          "regression: Shawarma passed before, crashes now")
    check("🚨" in text and "passed before, fail now" in text, "the check says so plainly")
    check(r["newly_fixed"] and all(x["test"] == "orders.yaml" for x in r["newly_fixed"]),
          "and notices the orders test it fixed as a bonus")
    t = loop.get(tid)
    check(t["status"] == "fix failed" and t["attempts"] == 3, "attempts are counted")

    # ---- 4. the real fix: proven, swept, compared
    text, jpg, r = await loop.check(tid, devs, apk=fixed, sweep=True)
    check(r["verdict"] == "PASS" and r["proven"] and "🔴→🟢" in text, "the fix is proven: failed before, passes now")
    check(r["sweep_total"] == 10 and not r["sweep_fails"], "and passes under all 5 conditions on both phones")
    check(r["confidence"] == 100, f"confidence 100% (got {r['confidence']})")
    vis = [v for v in r["visuals"] if v["n"] == 2]
    check(vis and vis[0]["changed"] > 1 and "Order #1042" in vis[0]["added"], "before/after shows what appeared")
    check(Path(vis[0]["image"]).exists(), "side-by-side comparison image written")
    rep = Path(r["report"]).read_text()
    check("BEFORE" in rep and "AFTER" in rep and "data:image/jpeg;base64" in rep and "PASS" in rep,
          "one-file HTML report with before and after")
    md = Path(r["pr"]).read_text()
    check("✅ InfiniteBuild: PASS" in md and "| Ticket test failed before the change | yes |" in md
          and "- [x]" in md, "PR description with the checklist")
    junit = Path(r["junit"]).read_text()
    check('failures="0"' in junit and "dark mode" in junit, "JUnit XML for CI, conditions included")
    check(loop.get(tid)["status"] == "verified", "ticket marked verified")

    # ---- 4b. visual review: only ever lowers a result
    text, imgs = loop.visual_review(tid, None)
    vid = f"{vis[0]['serial']}#3"
    check(vid in text and imgs and imgs[0][:2] == b"\xff\xd8", f"visual review shows the changed screens as images ({vid})")
    check(vis[0].get("regions"), "the comparison boxes the areas that changed")
    out, _ = loop.visual_review(tid, [{"id": vid, "verdict": "intended", "note": "the orders now show"}])
    r1 = json.loads((Path(r["report"]).parent / "result.json").read_text())
    check(r1["verdict"] == "PASS" and r1["confidence"] == 100, "an 'intended' review leaves PASS alone")
    check("Visual review" in Path(r["report"]).read_text() and "the orders now show" in Path(r["pr"]).read_text(),
          "the review is in the report and the PR description")
    out, _ = loop.visual_review(tid, [{"id": "nope#1", "verdict": "intended"}, {"id": vid, "verdict": "great"}])
    check("no review recorded" in out, "unknown ids and verdicts are refused")
    out, _ = loop.visual_review(tid, [{"id": vid, "verdict": "regression", "note": "the total is cut off"}])
    r2 = json.loads((Path(r["report"]).parent / "result.json").read_text())
    check(r2["verdict"] == "FAIL" and r2["confidence"] <= 75 and loop.get(tid)["status"] == "fix failed",
          "a regression review fails the check and the ticket")
    out, _ = loop.visual_review(tid, [{"id": vid, "verdict": "intended"}])
    r3 = json.loads((Path(r["report"]).parent / "result.json").read_text())
    check(r3["verdict"] == "FAIL" and r3["visual_review"]["items"][0]["verdict"] == "regression",
          "a later review can't undo a regression (an agent can't wave its own fix through)")
    # the independent Claude reviewer, against a fake API
    from aiohttp import web as _web
    seen = {}
    async def fake_api(req):
        seen["key"], seen["body"] = req.headers.get("x-api-key"), await req.json()
        return _web.json_response({"content": [{"type": "text", "text": '[{"id": "%s", "verdict": "unclear", "note": "hard to say"}]' % vid}]})
    app = _web.Application(); app.router.add_post("/v1/messages", fake_api)
    run_ = _web.AppRunner(app); await run_.setup(); site_ = _web.TCPSite(run_, "127.0.0.1", 0); await site_.start()
    port_ = site_._server.sockets[0].getsockname()[1]
    os.environ.update(INFINITEBUILD_VISUAL_REVIEW="claude", ANTHROPIC_API_KEY="sk-ant-test",
                      INFINITEBUILD_ANTHROPIC_API=f"http://127.0.0.1:{port_}/v1/messages", no_proxy="127.0.0.1,localhost")
    try:
        text, jpg, r = await loop.check(tid, devs, apk=fixed, sweep=False)
    finally:
        for k in ("INFINITEBUILD_VISUAL_REVIEW", "ANTHROPIC_API_KEY", "INFINITEBUILD_ANTHROPIC_API", "no_proxy"):
            os.environ.pop(k, None)
        await run_.cleanup()
    imgs_sent = [b for b in seen.get("body", {}).get("messages", [{}])[0].get("content", []) if b.get("type") == "image"]
    check(seen.get("key") == "sk-ant-test" and imgs_sent, "Claude reviewer: gets the changed screens as images")
    check(r["verdict"] == "PASS" and r["confidence"] == r["confidence_before_review"] - 5 and "visual review" in text and "unclear" in text,
          f"Claude reviewer: 'unclear' lowers confidence a little, keeps PASS ({r['confidence']})")
    check(loop.get(tid)["status"] == "verified", "ticket verified again after the re-check")

    # ---- 5. a bug that only shows up under one condition
    t2 = loop.open_ticket("Pay now button missing at night", project=str(proj))
    hidden = apk("darkbug", "bug:dark-pay fix:shawarma")
    text, _ = await loop.look(t2["id"], PAY, devs, app=APP, apk=hidden, suite=False)
    t2 = loop.get(t2["id"])
    check(t2["status"] == "reproduced" and t2["before"]["only_with"] == ["dark mode"],
          "condition hunt: it only fails in dark mode")
    check("only with dark mode" in text, "and says so")
    text, _, r = await loop.check(t2["id"], devs, apk=hidden, suite=False)
    check(r["verdict"] == "FAIL" and {x["condition"] for x in r["sweep_fails"]} == {"dark mode"},
          "an unchanged build still fails the dark-mode sweep")

    # ---- 6. feature request: gap confirmed, then built
    t3 = loop.open_ticket("Feature request: as a user I want to see allergens on the menu",
                          project=str(proj))
    check(t3["kind"] == "feature", "feature request recognised")
    steps = "[launch, {tap: Menu}, {assert_text: Allergens}]"
    text, _ = await loop.look(t3["id"], steps, devs, app=APP, apk=fixed, hunt=False, suite=False)
    check(loop.get(t3["id"])["status"] == "gap confirmed", "missing feature confirmed before building")
    text, _, r = await loop.check(t3["id"], devs, apk=apk("allergens", "feature:allergens fix:shawarma"),
                                  suite=False, sweep=False)
    check(r["verdict"] == "PASS" and r["proven"], "feature built and proven")

    # ---- 7. race two candidate builds
    t4 = loop.open_ticket("Orders empty again on the new branch", project=str(proj))
    await loop.look(t4["id"], ORDERS, devs, app=APP, apk=buggy, hunt=False, suite=False)
    text, res = await loop.race(t4["id"], [broke_other, fixed], devs, suite=False, sweep=False)
    check(res["ranked"][0]["apk"] == fixed or res["ranked"][0]["verdict"] == "PASS", "race ranks a passing build first")
    check(len({tuple(x["devices"]) for x in res["ranked"]}) == 2, "each build got its own device")
    check("🏁 2 builds" in text, "race summary")

    # ---- 8. attempt limit
    t5 = loop.open_ticket("Orders broken for good", project=str(proj))
    await loop.look(t5["id"], ORDERS, devs, app=APP, apk=buggy, hunt=False, suite=False)
    for _ in range(2):
        text, _, r = await loop.check(t5["id"], devs, apk=buggy, suite=False, sweep=False, max_attempts=2)
    check(loop.get(t5["id"])["status"] == "needs a human" and "🙋" in text, "after the limit it asks for a human")

    # ---- 8b. shrink a long repro to its trigger, and the flake guard
    t7 = loop.open_ticket("App crashes on Shawarma", project=str(proj))
    crashy = apk("crashy", "bug:shawarma-crash")
    long = "[launch, {tap: Orders}, back, {tap: Menu}, {tap: Falafel}, back, {tap: Shawarma}, {assert_text: Checkout}]"
    await loop.look(t7["id"], long, devs, app=APP, apk=crashy, hunt=False, suite=False)
    text, steps = await loop.shrink(t7["id"], devs)
    check(steps == ["launch", {"tap": "Menu"}, {"tap": "Shawarma"}], f"shrink finds the 3-step trigger (got {steps})")
    check("NullPointerException" in text and "removed 5" in text, "and says the failure stayed the same")
    check("tap: Orders" not in (proj / "tests" / "tickets" / f"{t7['id']}.yaml").read_text(), "the ticket test is updated")
    text, _, r = await loop.check(t7["id"], devs, apk=fixed, suite=False, sweep=False, repeat=3)
    check(r["verdict"] == "PASS" and "passed 3 times in a row" in text, "flake guard: passed 3 times in a row")

    # ---- 9. memory of fixes
    loop.close(tid, "Orders query used the wrong restaurant id", ["src/orders/api.ts"])
    sim = loop.similar("The orders list is empty for my restaurant")
    check(sim and sim[0]["id"] == tid and sim[0]["fix"]["notes"].startswith("Orders query"),
          "a new similar ticket finds how the old one was fixed")
    t6 = loop.open_ticket("Orders list empty after login", project=str(proj))
    check("🧠 similar to" in loop.describe(t6) and "wrong restaurant id" in loop.describe(t6),
          "and the new ticket shows that hint up front")

    # ---- 10. a CI machine with only the committed ticket
    idx = loop._index()
    saved = idx.read_text()
    idx.unlink()
    os.environ["INFINITEBUILD_PROJECT"] = str(proj)
    try:
        check(loop.folder(tid) == Path(t["folder"]), "a ticket committed with the app is found without the index")
    finally:
        del os.environ["INFINITEBUILD_PROJECT"]
        idx.write_text(saved)

    # ---- 11. CLI exit codes
    env = {**os.environ}
    cli = [sys.executable, "-m", "infinitebuild"]
    root = str(Path(__file__).resolve().parents[1])
    r = subprocess.run(cli + ["ticket", "check", tid, "--apk", fixed, "--no-suite", "--no-sweep", "--json"],
                       capture_output=True, text=True, env=env, cwd=root)
    check(r.returncode == 0 and json.loads(r.stdout.strip().splitlines()[-1])["verdict"] == "PASS",
          "CLI: ticket check exits 0 on PASS with JSON")
    r = subprocess.run(cli + ["ticket", "check", tid, "--apk", buggy, "--no-suite", "--no-sweep"],
                       capture_output=True, text=True, env=env, cwd=root)
    check(r.returncode == 1 and "FAIL" in r.stdout, "CLI: exits 1 on FAIL")
    r = subprocess.run(cli + ["ticket", "status"], capture_output=True, text=True, env=env, cwd=root)
    check(tid in r.stdout, "CLI: ticket status lists tickets")

    # ---- 12. server mode
    await server_tests(proj, fixed, buggy, devs)


async def server_tests(proj, fixed, buggy, devs):
    from aiohttp.test_utils import TestClient, TestServer
    from infinitebuild import server, loop
    from infinitebuild.claims import all_claims
    os.environ["INFINITEBUILD_WEBHOOK_SECRET"] = "s3cret"
    os.environ["INFINITEBUILD_PROJECT"] = str(proj)
    app = server.make_app("tok123", max_jobs=1)
    async with TestClient(TestServer(app)) as c:
        H = {"Authorization": "Bearer tok123"}
        r = await c.get("/health")
        check(r.status == 200 and (await r.json())["ok"], "server: health without a token")
        r = await c.get("/api/v1/tickets")
        check(r.status == 401, "server: the API refuses requests without the token")
        r = await c.get("/api/v1/tickets", headers={"Authorization": "Bearer wrong"})
        check(r.status == 401, "server: and with a wrong token")
        r = await c.get("/api/v1/devices", headers=H)
        check(len((await r.json())["devices"]) == 2, "server: lists devices")
        r = await c.post("/api/v1/builds?name=fixed.apk", data=Path(fixed).read_bytes(), headers=H)
        up = await r.json()
        check(r.status == 200 and Path(up["path"]).read_text() == "fix:shawarma", "server: build upload")
        r = await c.post("/api/v1/tickets", json={"text": "Orders screen empty", "project": str(proj)}, headers=H)
        tid = (await r.json())["ticket"]["id"]
        check(r.status == 201, "server: open a ticket")
        r = await c.post(f"/api/v1/tickets/{tid}/look", headers=H,
                         json={"steps": ORDERS, "app": APP, "apk": buggy, "hunt": False, "suite": False})
        j1 = (await r.json())["job"]
        r = await c.post(f"/api/v1/tickets/{tid}/check", headers=H,
                         json={"apk": up["path"], "suite": False, "sweep": False})
        j2 = (await r.json())["job"]
        check(r.status == 202 and j2["status"] == "queued", "server: jobs queue (one at a time here)")
        for _ in range(240):
            a = await (await c.get(f"/api/v1/jobs/{j1['id']}", headers=H)).json()
            if a["status"] in ("done", "failed"):
                break
            await asyncio.sleep(0.25)
        check(a["status"] == "done" and a["result"]["status"] == "reproduced", "server: look job done")
        check(len(a["devices"]) == 2, "server: the job leased the devices")
        for _ in range(240):
            b = await (await c.get(f"/api/v1/jobs/{j2['id']}", headers=H)).json()
            if b["status"] in ("done", "failed"):
                break
            await asyncio.sleep(0.25)
        check(b["status"] == "done" and b["result"]["verdict"] == "PASS", "server: check job PASS")
        check(b["started"] >= a["finished"] - 0.01, "server: the second job waited for the devices")
        check(not any(o["owner"].startswith("job-") for o in all_claims().values()), "server: devices released after")
        r = await c.get(f"/api/v1/tickets/{tid}/report", headers=H)
        check(r.status == 200 and "AFTER" in await r.text(), "server: serves the HTML report")
        r = await c.get(f"/api/v1/tickets/{tid}/pr.md", headers=H)
        check("PASS" in await r.text(), "server: serves the PR description")
        # GitHub webhook
        issue = {"action": "opened", "issue": {"number": 7, "title": "Crash when tapping Shawarma",
                                                "body": "The app crashes. It should open checkout.",
                                                "html_url": "https://github.com/acme/app/issues/7",
                                                "author_association": "MEMBER",
                                                "labels": [{"name": "infinitebuild"}, {"name": "bug"}]}}
        raw = json.dumps(issue).encode()
        sig = "sha256=" + hmac.new(b"s3cret", raw, hashlib.sha256).hexdigest()
        r = await c.post("/hooks/github", data=raw, headers={"X-GitHub-Event": "issues", "X-Hub-Signature-256": "sha256=bad"})
        check(r.status == 401, "webhook: bad signature refused")
        r = await c.post("/hooks/github", data=raw, headers={"X-GitHub-Event": "issues", "X-Hub-Signature-256": sig})
        d = await r.json()
        check(r.status == 201 and loop.get(d["ticket"])["kind"] == "bug" and "autopilot off" in d["autopilot"],
              "webhook: a labeled issue opens a ticket")
        r = await c.post("/hooks/github", data=raw, headers={"X-GitHub-Event": "issues", "X-Hub-Signature-256": sig})
        check("already open" in (await r.json()).get("ignored", ""), "webhook: the same issue isn't opened twice")
        # autopilot: a fake agent command gets the ticket on its own branch
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init"], cwd=proj)
        agent = W / "agent.py"
        agent.write_text("import os,sys;open(os.path.join(os.environ['INFINITEBUILD_PROJECT'],'AGENT_RAN'),'w')"
                         ".write(os.environ['INFINITEBUILD_TICKET']+'\\n'+sys.argv[-1])")
        os.environ["INFINITEBUILD_AUTOPILOT"] = f"{sys.executable} {agent} {{prompt}}"
        issue["issue"].update(number=8, html_url="https://github.com/acme/app/issues/8", title="Orders blank")
        raw = json.dumps(issue).encode()
        sig = "sha256=" + hmac.new(b"s3cret", raw, hashlib.sha256).hexdigest()
        r = await c.post("/hooks/github", data=raw, headers={"X-GitHub-Event": "issues", "X-Hub-Signature-256": sig})
        d = await r.json()
        check("autopilot started" in d["autopilot"] and "infinitebuild/" in d["autopilot"], "autopilot: agent started on a branch")
        tk = loop.get(d["ticket"])
        ran = Path(tk["autopilot"]["folder"]) / "AGENT_RAN"
        for _ in range(40):
            if ran.exists():
                break
            await asyncio.sleep(0.25)
        body = ran.read_text() if ran.exists() else ""
        check(body.startswith(d["ticket"]) and "ticket_check" in body and "Orders blank" in body,
              "autopilot: the agent gets the ticket and the loop instructions, in its own worktree")
        del os.environ["INFINITEBUILD_AUTOPILOT"]
    from infinitebuild.dashboard import make_app as dash
    async with TestClient(TestServer(dash()), cookies={"ib_local": __import__("infinitebuild.dashboard", fromlist=["x"]).local_key()}) as c:
        r = await c.get("/tickets")
        page = await r.text()
        check(r.status == 200 and "Orders list is empty" in page and "needs a human" in page, "dashboard: tickets page")
        tid = next(x["id"] for x in loop.all_tickets() if loop.get(x["id"]).get("checks"))
        r = await c.get(f"/tickets/{tid}/report")
        check(r.status == 200 and "BEFORE" in await r.text(), "dashboard: opens a ticket's report")


asyncio.run(main())
print(f"\nALL {n} TICKET LOOP + SERVER CHECKS PASSED")
