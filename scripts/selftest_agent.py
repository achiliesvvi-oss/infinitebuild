"""Fast-loop tools: record flows -> tests, sharded/matrix runs, self-healing, diagnose with source
lines, verify (update + test + diagnosis), watch mode, bug hunts, CLAUDE.md. Uses the fake adb plus a
fake React Native project (fake Gradle + fake Metro).
Run from an empty folder:
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=$PWD/home python /path/to/scripts/selftest_agent.py"""
import asyncio, json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tempfile as _tf
FAKE_STATE = Path(os.environ.get("FAKE_ADB_STATE") or Path(_tf.gettempdir()) / "fakeadb")
os.environ.setdefault("INFINITEBUILD_METRO_PORT", "18093")
os.environ.setdefault("INFINITEBUILD_PRINTER", "0")
n = 0
def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c: sys.exit(1)
    n += 1
def fake(serial): return json.loads((FAKE_STATE / f"{serial}.json").read_text())

# ---- a fake React Native project
P = Path.cwd() / "app"
(P / "android/app/src/main/java/com/platter/demo").mkdir(parents=True, exist_ok=True); (P / "src").mkdir(exist_ok=True)
(P / "package.json").write_text(json.dumps({"dependencies": {"react-native": "0.76.0"}}))
(P / "android/app/build.gradle").write_text('android { defaultConfig { applicationId "com.platter.demo" } }')
(P / "android/app/src/main/java/com/platter/demo/MenuActivity.kt").write_text(
    "\n".join(f"// line {k}" for k in range(1, 88)) + "\n        val price = item.price!!  // line 88\n" + "\n".join(f"// line {k}" for k in range(89, 95)))
(P / "src/App.tsx").write_text("v1")
g = P / "android/gradlew"
g.write_text('#!/bin/bash\nmkdir -p app/build/outputs/apk/debug\necho "$(date +%s%N)" > app/build/outputs/apk/debug/app-debug.apk\n'); g.chmod(0o755)
METRO = Path.cwd() / "fakemetro.py"
METRO.write_text(f'''from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b"packager-status:running")
    def do_POST(self): self.send_response(200); self.end_headers()
HTTPServer(("127.0.0.1",{os.environ["INFINITEBUILD_METRO_PORT"]}),H).serve_forever()
''')
os.environ["INFINITEBUILD_METRO_CMD"] = f"{sys.executable} {METRO}"
T = P / "tests"; T.mkdir(exist_ok=True)

async def main():
    from infinitebuild import mcp_server as M, agent
    check("verify" in agent.PLAYBOOK and "diagnose" in agent.PLAYBOOK, "playbook ships with the MCP server")

    # 1) record a flow into a test
    await M.record_flow("emulator-5554")
    await M.launch_app("com.platter.demo", "emulator-5554")
    await M.tap_text("emulator-5554", "Menu")
    await M.check_text("emulator-5554", "Shawarma")
    await M.press_key("emulator-5554", "BACK")
    r = await M.save_flow("emulator-5554", "Open the menu", str(T))
    spec = json.loads(json.dumps(__import__("yaml").safe_load((T / "open_the_menu.yaml").read_text())))
    check(spec["app"] == "com.platter.demo" and spec["steps"][:4] == ["launch", {"tap": "Menu"}, {"assert_text": "Shawarma"}, "back"],
          f"recorded flow saved as a test: {spec['steps'][:4]}")

    # 2) sharded vs matrix runs
    for k in range(3):
        (T / f"slow_{k}.yaml").write_text(f"name: slow {k}\napp: com.platter.demo\nsteps:\n  - launch\n  - sleep: 1\n  - assert_text: Welcome\n")
    t0 = time.monotonic()
    r = await agent.run_suite(T, await M.fleet.devices("emulator-5554"), "shard")
    one = time.monotonic() - t0
    t0 = time.monotonic()
    r2 = await agent.run_suite(T, await M.fleet.devices("all"), "shard")
    two = time.monotonic() - t0
    used = {res["serial"] for s in r2["summaries"] for res in s["results"]}
    check(r2["runs"] == 4 and r2["failed"] == 0 and used == {"emulator-5554", "emulator-5556"},
          f"shard: 4 tests once each, spread over both devices ({one:.1f}s on 1 device → {two:.1f}s on 2)")
    check(two < one * 0.8, "sharding is faster")
    r3 = await agent.run_suite(T, await M.fleet.devices("all"), "matrix")
    check(r3["runs"] == 8, "matrix: every test on every device")

    # 3) self-healing: renamed button is healed, changed assertion is not
    (T / "healme.yaml").write_text('name: heal me\napp: com.platter.demo\nsteps:\n  - launch\n  - tap: "Menuu"\n  - assert_text: Shawarma\n')
    (T / "noheal.yaml").write_text('name: no heal\napp: com.platter.demo\nsteps:\n  - launch\n  - assert_text: {text: "Welcome to Platterr", timeout: 1}\n')
    r = await agent.run_suite([T / "healme.yaml", T / "noheal.yaml"], await M.fleet.devices("emulator-5554"), "shard")
    text = agent.format_suite(r)
    healed = [h for s in r["summaries"] for res in s["results"] for h in res["healed"]]
    check(healed and healed[0]["was"] == "Menuu" and healed[0]["now"] == "Menu", "renamed button healed: Menuu → Menu")
    check("FAIL noheal.yaml" in text and "FAIL healme.yaml" not in text, "assertions are never healed")
    changed = agent.apply_heals("runs")
    check(any("healme.yaml" in c for c in changed) and '"Menu"' in (T / "healme.yaml").read_text(), "apply_heals rewrote the test")
    (T / "noheal.yaml").unlink()

    # 4) diagnose maps the crash to the source line
    await M.launch_app("com.platter.demo", "emulator-5556"); await M.tap_text("emulator-5556", "Menu")
    await M.tap_text("emulator-5556", "Shawarma")
    d = await M.diagnose("emulator-5556", str(P))
    check("NullPointerException" in d[0] and "MenuActivity.kt:88" in d[0] and ">    88 |" in d[0] and "item.price!!" in d[0],
          "diagnose: crash + exact source line")
    check(len(d) == 2, "diagnose includes a screenshot")

    # 5) verify: update + sharded tests + first failure diagnosed
    (T / "crash.yaml").write_text("name: order shawarma\napp: com.platter.demo\nsteps:\n  - launch\n  - tap: Menu\n  - tap: Shawarma\n  - assert_text: Checkout\n")
    v = await M.verify(str(P), "", "emulator-5556")
    check("update: rebuilt + installed" in v[0] or "update: installed" in v[0] or "update:" in v[0], "verify updated the app")
    check("❌" in v[0] and "FIRST FAILURE, DIAGNOSED" in v[0] and "MenuActivity.kt:88" in v[0], "verify: failure diagnosed with source")
    (T / "crash.yaml").unlink()
    v = await M.verify(str(P), "", "all")
    check("✅" in v[0] and "rebuilt" not in v[0], "verify green on the whole fleet, no rebuild")
    v = await M.verify(str(P), "", "all")
    check("JS reload only" in v[0], "next verify is a JS-only reload (no build, no install)")

    # 6) watch mode: save a file -> update + affected tests -> dashboard status
    (T / "scoped.yaml").write_text("name: scoped\ncovers: [\"src/payments/*\"]\napp: com.platter.demo\nsteps:\n  - launch\n")
    task = asyncio.create_task(agent.watch(str(P), str(T), "all", 0.2, log=lambda m: None))
    await asyncio.sleep(1.5)
    (P / "src/App.tsx").write_text("v2")
    for _ in range(60):
        await asyncio.sleep(0.5)
        st = json.loads((agent.DF_HOME / "watch.json").read_text())
        if st["state"] in ("passed", "failed"):
            break
    task.cancel()
    check(st["state"] == "passed" and "5/5" in st["summary"], f"watch: change → update → tests → status ({st['summary'][:60]})")
    check(agent.affected_tests(T, [str(P / "src/payments/pay.ts")], P) and
          all("scoped" not in str(t) for t in agent.affected_tests(T, [str(P / "src/App.tsx")], P)),
          "covers: limits which tests rerun")

    # 7) bug hunt: deduplicated crashes with source
    for s in ("emulator-5554", "emulator-5556"):
        st_ = fake(s); st_["screen"] = "launcher"; json.dump(st_, open(FAKE_STATE / f"{s}.json", "w"))
    h = await M.bug_hunt("com.platter.demo", "emulator-5556,emulator-5554", 0.05, str(P))
    check("1 unique crash" in h and "NullPointerException" in h and "MenuActivity.kt:88" in h, "bug hunt: unique crash + source")
    check(Path(h.split("report: ")[1].split(" ")[0]).exists(), "bug hunt report written")

    # 8) CLAUDE.md for the app repo
    path = agent.init_agent(str(P)); agent.init_agent(str(P))
    md = Path(path).read_text()
    check(md.count("## Testing on devices with InfiniteBuild") == 1 and "com.platter.demo" in md, "init-agent writes CLAUDE.md (idempotent)")
    print(f"\nALL {n} AGENT CHECKS PASSED")

try:
    asyncio.run(main())
finally:
    subprocess.run(["pkill", "-f", str(METRO)])
