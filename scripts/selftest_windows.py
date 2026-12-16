"""Cross-platform pieces, with the Windows-specific behaviour exercised when run on Windows (CI runs it
on windows-latest): process checks that never kill, locks between processes, delayed stops,
fake adb through Python, claims across processes, version junctions, Start-menu shortcuts, AI-tool
config paths, the bash/Python launcher Claude Code uses, doctor, the dashboard, and the PowerShell
installers' syntax. Run from an empty folder:
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=<folder>/home python /path/to/scripts/selftest_windows.py"""
import asyncio, json, os, shutil, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.environ.setdefault("INFINITEBUILD_PRINTER", "0")
os.environ.setdefault("INFINITEBUILD_BT_PRINT", "0")
W = Path.cwd().resolve()
WIN = sys.platform == "win32"
n = 0
def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c: sys.exit(1)
    n += 1

from infinitebuild import plat

# ---- 1. paths
check(plat.venv_bin(Path("v"), "python") == (Path("v/Scripts/python.exe") if WIN else Path("v/bin/python")), "venv paths per OS")
check(plat.sdk_tool(Path("sdk"), "emulator", "emulator").name == ("emulator.exe" if WIN else "emulator"), "SDK tool names per OS")
dw = plat.detached(win=True)["creationflags"]
check(dw & plat.CREATE_NO_WINDOW and not dw & plat.DETACHED_PROCESS,
      "Windows: emulators get a hidden console (no DETACHED_PROCESS, so qemu/netsim don't pop up windows)")
check(plat.hidden_flags(0) == plat.CREATE_NO_WINDOW and plat.hidden_flags(plat.CREATE_NEW_CONSOLE) == plat.CREATE_NEW_CONSOLE,
      "Windows: children of the tray app are hidden unless a console was asked for")
check(plat.hide_console_windows() is False or WIN, "console hiding only ever applies on Windows")
from infinitebuild.resources import defender_command
dc = defender_command([r"C:\Users\O'Neil\AppData\Local\Android\Sdk", r"C:\Users\a$b\.gradle"])[-1]
check("-Verb RunAs" in dc and "Add-MpPreference -ExclusionPath" in dc and "O''Neil" in dc and "a`$b" in dc,
      "Defender exclusions: one admin prompt, paths quoted safely")
check(plat.cmd_for("x/fake_adb.py") == [sys.executable, "x/fake_adb.py"] and plat.cmd_for("adb") == ["adb"], "Python scripts run through Python")
check(plat.default_backend() in ("avd", "redroid") and (plat.default_backend() == "avd") == (sys.platform != "linux") or os.environ.get("INFINITEBUILD_BACKEND"),
      "official emulator on macOS/Windows, Docker Android on Linux")

# ---- 2. processes: checking never kills; stopping works; delayed stops work
sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
check(plat.pid_alive(sleeper.pid), "a running process is seen as running")
time.sleep(0.3)
check(sleeper.poll() is None, "checking a process leaves it running (os.kill(pid, 0) would end it on Windows)")
plat.kill(sleeper.pid)
sleeper.wait(10)
check(not plat.pid_alive(sleeper.pid), "kill stops it")
s2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
env = {**os.environ, "PYTHONPATH": str(REPO)}
os.environ["PYTHONPATH"] = str(REPO)
plat.kill_later(s2.pid, 1)
for _ in range(80):
    if s2.poll() is not None:
        break
    time.sleep(0.1)
check(s2.poll() is not None, "kill_later stops a process after a delay, from a detached helper")

# ---- 3. a lock that works between processes
counter = W / "counter.txt"; counter.write_text("0")
lock = W / "c.lock"
code = ("import sys;from pathlib import Path;sys.path.insert(0,sys.argv[3]);from infinitebuild.plat import file_lock\n"
        "for _ in range(40):\n with file_lock(Path(sys.argv[2])):\n  p=Path(sys.argv[1]);v=int(p.read_text());p.write_text(str(v+1))")
ps = [subprocess.Popen([sys.executable, "-c", code, str(counter), str(lock), str(REPO)]) for _ in range(3)]
for p in ps:
    p.wait(60)
check(counter.read_text() == "120", f"file_lock keeps 3 processes from clashing ({counter.read_text()}/120)")

# ---- 4. fake adb through Python, refs, batch steps, claims across processes
async def devices_part():
    from infinitebuild import fleet, mcp_server as M
    devs = await fleet.devices("all")
    check([d.serial for d in devs] == ["emulator-5554", "emulator-5556"], "adb devices listed (fake adb run through Python)")
    await M.launch_app("com.platter.demo", "emulator-5554")
    check('@e2 [button] "Menu"' in await M.snapshot("emulator-5554"), "snapshot with refs")
    out = await M.do_steps("emulator-5554", "[{tap: Orders}, {assert_text: Your orders}]")
    check(out.startswith("✅"), "batch steps")
    fleet.RESPECT_CLAIMS = True
    await M.claim_devices("emulator-5554")
    other = subprocess.run([sys.executable, "-c",
                            "import asyncio,sys;sys.path.insert(0,sys.argv[1]);from infinitebuild import fleet\n"
                            "fleet.RESPECT_CLAIMS=True\nprint([d.serial for d in asyncio.run(fleet.devices('all'))])", str(REPO)],
                           capture_output=True, text=True, env={**os.environ, "INFINITEBUILD_SESSION": "teammate"})
    check("['emulator-5556']" in other.stdout, "another process sees the claimed device as taken")
    await M.release_devices()
    fleet.RESPECT_CLAIMS = False
    doc = await M.doctor()
    check("Python" in doc and "Free disk" in doc and "Memory" in doc, "doctor runs (memory and disk read on this OS)")
asyncio.run(devices_part())

# ---- 5. version folders: junction on Windows, symlink elsewhere
from infinitebuild import updater
root = W / "IB"; (root / "versions" / "1.0").mkdir(parents=True); (root / "versions" / "2.0").mkdir()
(root / "versions" / "1.0" / "v.txt").write_text("1"); (root / "versions" / "2.0" / "v.txt").write_text("2")
updater.ROOT = root
updater._relink(root / "versions" / "1.0")
check((root / "current" / "v.txt").read_text() == "1", "current points at the active version")
updater._relink(root / "versions" / "2.0")
check((root / "current" / "v.txt").read_text() == "2" and (root / "versions" / "1.0" / "v.txt").exists(),
      "switching versions keeps the old one (for going back)")

# ---- 6. Start-menu and desktop shortcuts (Windows)
if WIN:
    os.environ["APPDATA"] = str(W / "Roaming"); os.environ["USERPROFILE"] = str(W / "User")
    (W / "Roaming/Microsoft/Windows/Start Menu/Programs").mkdir(parents=True); (W / "User/Desktop").mkdir(parents=True)
    from infinitebuild.winapp import make_shortcuts
    made = make_shortcuts()
    check(len(made) == 2 and all(Path(m).exists() for m in made), "Start-menu and desktop shortcuts created")
else:
    from infinitebuild.winapp import make_shortcuts
    check(make_shortcuts() == [], "shortcuts are Windows-only")

# ---- 7. AI-tool config locations on this OS
fake_home = W / "home2"; appdata = W / "appdata"
(fake_home / ".cursor").mkdir(parents=True); (appdata / "Claude").mkdir(parents=True)
env2 = {**os.environ, "HOME": str(fake_home), "USERPROFILE": str(fake_home), "APPDATA": str(appdata)}
env2.pop("INFINITEBUILD_CLIENT_HOME", None)
r = subprocess.run([sys.executable, "-c", "import sys;sys.path.insert(0,sys.argv[1]);from infinitebuild import clients;print(clients.connect())",
                    str(REPO)], capture_output=True, text=True, env=env2)
check("cursor: connected" in r.stdout and json.loads((fake_home / ".cursor/mcp.json").read_text())["mcpServers"]["infinitebuild"],
      "Cursor connected in this OS's location")
if WIN:
    check(json.loads((appdata / "Claude/claude_desktop_config.json").read_text())["mcpServers"]["infinitebuild"],
          "Claude desktop app connected in %APPDATA%")

# ---- 8. the launcher Claude Code uses: Python on Windows (bash elsewhere)
proc = subprocess.Popen([sys.executable, str(REPO / "claude-plugin/scripts/run-mcp.sh")], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={**os.environ, "INFINITEBUILD_DASHBOARD": "0"})
msg = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18",
                  "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}) + "\n"
try:
    out, _ = proc.communicate(msg.encode(), timeout=60)
except subprocess.TimeoutExpired:
    proc.kill(); out, _ = proc.communicate()
check(b"serverInfo" in out and b"infinitebuild" in out.lower(), "the plugin launcher starts InfiniteBuild's tools when run by Python")

# ---- 9. dashboard + share links on this OS
async def dash():
    import socket
    from infinitebuild.dashboard import start_dashboard
    from infinitebuild import mcp_server as M, share
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    share.PORT = port
    runner = await start_dashboard(port)
    def get(path, headers=None):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Cookie": "ib_local=" + __import__("infinitebuild.dashboard", fromlist=["x"]).local_key(), **(headers or {})}), timeout=15) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, ""
    code, body = await asyncio.to_thread(get, "/api/devices")
    check(code == 200 and len(json.loads(body)) == 2, "dashboard serves the device list")
    link = await M.share_link("emulator-5554", 5)
    tok = link.split("/s/")[1].split()[0]
    t = {"Cf-Connecting-Ip": "203.0.113.9"}
    a = (await asyncio.to_thread(get, f"/s/{tok}", t))[0]
    b = (await asyncio.to_thread(get, "/api/devices", t))[0]
    check(a == 200 and b == 404, "share link works through a tunnel; the dashboard doesn't")
    await M.stop_sharing()
    await runner.cleanup()
asyncio.run(dash())

# ---- 10. the PowerShell installers parse cleanly
pwsh = shutil.which("pwsh") or shutil.which("powershell")
if pwsh:
    for f in ("install.ps1", "scripts/start_windows.ps1"):
        ps = ("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('" + str(REPO / f) +
              "',[ref]$t,[ref]$e);if($e.Count){$e|ForEach-Object{$_.Message};exit 1}")
        r = subprocess.run([pwsh, "-NoProfile", "-Command", ps], capture_output=True, text=True)
        check(r.returncode == 0, f"{f} has no PowerShell syntax errors {r.stdout.strip()[:200]}")
else:
    print("skip PowerShell syntax check (no PowerShell here)")
print(f"\nALL {n} WINDOWS/CROSS-PLATFORM CHECKS PASSED")
