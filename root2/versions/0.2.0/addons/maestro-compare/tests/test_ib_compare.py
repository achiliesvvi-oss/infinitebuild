"""ib-compare against a fake maestro and adb:  python tests/test_ib_compare.py"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
TOOL = HERE.parent / "ib_compare.py"
W = Path(tempfile.mkdtemp())
n = 0


def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        sys.exit(1)
    n += 1


ENV = {**os.environ, "IBC_ADB": str(HERE / "fake_adb.py"), "IBC_MAESTRO": str(HERE / "fake_maestro.py"),
       "FAKE_STATE": str(W / "state"), "FAKE_DEVICES": "emulator-5554,emulator-5556"}
flows = W / ".maestro"; (flows / "smoke").mkdir(parents=True)
(flows / "orders.yaml").write_text("appId: com.acme.pos\n# fails-with: bug:orders\n---\n- launchApp\n- tapOn: Orders\n"
                                   "- assertVisible: \"Order #1042\"\n")
(flows / "smoke" / "menu.yaml").write_text("appId: com.acme.pos\n# fails-with: bug:menu\n---\n- launchApp\n- tapOn: Menu\n")
(flows / "smoke" / "login.yaml").write_text("appId: com.acme.pos\n# fails-with: bug:login\n---\n- launchApp\n")
(flows / "config.yaml").write_text("flows: ['*']\n")
old = W / "main.apk"; old.write_text("bug:orders bug:login")
new = W / "pr.apk"; new.write_text("red")
broke = W / "broke.apk"; broke.write_text("bug:menu bug:login")


def ibc(*a):
    return subprocess.run([sys.executable, str(TOOL), *a], env=ENV, capture_output=True, text=True, cwd=W)


# 1) the fix: orders fixed, login was already broken before (not blamed? it's fixed too), nothing regresses
t0 = time.monotonic()
r = ibc("--flows", ".maestro", "--before", str(old), "--after", str(new), "--ticket-flows", ".maestro/orders.yaml",
        "--title", "PLAT-123 Orders list empty", "--step-shots", "--json", "--out", "out1")
secs = time.monotonic() - t0
check(r.returncode == 0, f"PASS exits 0 ({r.stderr[-400:]})")
s = json.loads(r.stdout)
check(s["verdict"] == "PASS" and s["proven"] and s["regressions"] == 0 and s["fixed"] == 4,
      "orders proven fixed on both devices, login fixed too, no regressions")
calls = (W / "state" / "calls.log").read_text().splitlines()
check(len(calls) == 12, "3 flows x 2 devices x before/after = 12 maestro runs (config.yaml skipped)")
check(secs < 12 * 0.6, f"devices ran in parallel ({secs:.1f}s for 12 runs of 0.6s)")
check(all("--device" in c and "--format junit" in c for c in calls), "each run targets one device, with JUnit output")
check(not list(flows.rglob(".ibc-*")), "step-shot copies of the flows are removed afterwards")
full = json.loads((W / "out1" / "summary.json").read_text())
orders = [x for x in full["rows"] if x["flow"].endswith("orders.yaml")]
check(orders and len(orders[0]["shots"]) == 3 and orders[0]["shots"][0]["before"], "a screenshot after every step, before and after")
check(orders[0]["target"] and orders[0]["state"] == "fixed", "the ticket flow is marked")
md = (W / "out1" / "pr.md").read_text()
check("✅ Before/after: PASS — PLAT-123" in md and "proven" in md and "🟢 fixed" in md, "PR comment")
rep = (W / "out1" / "report.html").read_text()
check("BEFORE" in rep and "data:image/png;base64" in rep, "one-file HTML report with screenshots")
check('failures="0"' in (W / "out1" / "junit.xml").read_text(), "JUnit for CI")

# 2) a change that fixes orders but breaks menu
(W / "state" / "calls.log").unlink()
r = ibc("--flows", ".maestro", "--before", str(old), "--after", str(broke), "--ticket-flows", ".maestro/orders.yaml",
        "--json", "--out", "out2")
s = json.loads(r.stdout)
check(r.returncode == 1 and s["verdict"] == "FAIL" and s["regressions"] == 2, "menu passed before, fails now: regression on both devices")
check(s["still_failing"] == 2, "login was failing before and still is: reported, not blamed")
md = (W / "out2" / "pr.md").read_text()
table = [l for l in md.splitlines() if l.startswith("| ") and "Flow" not in l]
check("🔴 regression" in table[0] and "🔴 regression" in table[1], "regressions listed first")
check("Assertion is false" in md, "the failure message comes from Maestro's JUnit")

# 3) install through your own command (e.g. pnpm dev:run), split mode
(W / "state" / "calls.log").unlink()
inst = W / "install.sh"
inst.write_text(f'#!/bin/bash\necho "$2 $4" >> {W}/installs.log\ncp "$4" "{W}/state/$2"\n'); inst.chmod(0o755)
r = ibc("--flows", ".maestro", "--before-cmd", f"{inst} --device {{device}} --build {old}",
        "--after-cmd", f"{inst} --device {{device}} --build {new}", "--mode", "split", "--json", "--out", "out3")
s = json.loads(r.stdout)
check(r.returncode == 0 and len((W / "installs.log").read_text().splitlines()) == 4, "--before-cmd/--after-cmd run once per device")
check(len((W / "state" / "calls.log").read_text().splitlines()) == 6, "split mode: each flow once, spread over the devices")

# 4) flake guard
r = ibc("--flows", ".maestro/orders.yaml", "--before", str(old), "--after", str(new), "--ticket-flows",
        ".maestro/orders.yaml", "--repeat", "3", "--json", "--out", "out4")
check(json.loads(r.stdout)["verdict"] == "PASS", "--repeat runs the ticket flow 3 times after")
check(len(list((W / "out4" / "after").rglob("report.xml"))) == 6, "3 runs x 2 devices")

# 5) a ticket flow that still fails is a FAIL even with no regressions
r = ibc("--flows", ".maestro/orders.yaml", "--before", str(old), "--after", str(old), "--ticket-flows",
        ".maestro/orders.yaml", "--json", "--out", "out5")
s = json.loads(r.stdout)
check(r.returncode == 1 and s["target_failing"] == 2 and not s["proven"], "the ticket flow still failing = FAIL")
r = ibc("--flows", "nope", "--out", "out6")
check(r.returncode != 0 and "no flow" in r.stderr, "clear error for a missing flow")
print(f"\nALL {n} IB-COMPARE CHECKS PASSED")
