"""Safety policy, audit log and enforcement, on the fake adb. Run from an empty folder:
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=$PWD/home python /path/to/scripts/selftest_safety.py"""
import asyncio, json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
W = Path.cwd().resolve()
os.environ["INFINITEBUILD_MANAGED_POLICY"] = str(W / "managed.yaml")
os.environ.pop("INFINITEBUILD_PROFILE", None)
n = 0


def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c:
        sys.exit(1)
    n += 1


async def main():
    from infinitebuild import policy
    home = Path(os.environ["INFINITEBUILD_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    user, managed = policy.user_path(), W / "managed.yaml"

    def setp(u=None, m=None):
        for f, d in ((user, u), (managed, m)):
            if d is None:
                f.unlink(missing_ok=True)
            else:
                f.write_text(d)
        return policy.load(refresh=True)

    pol = setp()
    check(pol["profile"] == "standard" and not pol["deny"] and pol["audit"], "default: standard, nothing blocked, audit on")
    pol = setp("profile: safe\n")
    check({"outbound", "autopilot", "real_devices"} <= pol["deny"] and pol["offline"] and pol["updates"] == "off",
          "safe: no outbound, autopilot or real devices; offline; updates off")
    pol = setp("profile: locked\n")
    check({"host", "device_shell"} <= pol["deny"], "locked: no host commands or device shell either")
    pol = setp("profile: standard\naudit: false\n", "profile: safe\n")
    check(pol["profile"] == "safe" and pol["audit"], "a user file can't loosen a managed one, or turn auditing off")
    pol = setp(None, "profile: standard\ndeny: [ticket_race]\nprojects: [" + str(W / "work") + "]\n")
    check(policy.denied("ticket_race") and not policy.denied("ticket_check"), "deny a single tool by name")
    (W / "work" / "acme").mkdir(parents=True, exist_ok=True)
    check(policy.denied("verify", {"project_dir": "/etc"}) and not policy.denied("verify", {"project_dir": str(W / "work" / "acme")}),
          "folders outside 'projects' are refused")
    pol = setp(f"projects: [{W}]\n", "projects: [" + str(W / "work") + "]\n")
    check(pol["projects"] == [], "a user can only narrow the managed folders, never widen them")
    pol = setp(None, "profile: [this is: broken\n")
    check(pol["profile"] == "locked", "a broken managed policy file locks things down instead of opening them")
    pol = setp(None, "profile: supersafe\n")
    check(pol["profile"] == "locked" and pol["errors"], "an unknown profile name locks down too")
    os.environ["INFINITEBUILD_OFFLINE"] = "1"
    pol = setp()
    check(pol["offline"] and "outbound" in pol["deny"] and not policy.allowed("update_check"), "INFINITEBUILD_OFFLINE=1")
    del os.environ["INFINITEBUILD_OFFLINE"]

    # ---- the guard on real tools
    import infinitebuild.mcp_server as m
    setp("profile: locked\n")
    out = await m.mcp.call_tool("verify", {})
    check("Blocked" in str(out) and "host" in str(out), "locked: verify is blocked (it builds the project on this computer)")
    out = await m.mcp.call_tool("test", {"update": False})
    check("Blocked" not in str(out), "locked: running tests without rebuilding still works")
    out = await m.mcp.call_tool("shell", {"device": "emulator-5554", "command": "id"})
    check("Blocked" in str(out), "locked: device shell blocked")
    out = await m.mcp.call_tool("fleet_status", {})
    check("Blocked" not in str(out), "locked: looking at devices still works")
    setp("profile: safe\n")
    out = await m.mcp.call_tool("file_bug", {"run_dir": "x", "device": "y"})
    check("Blocked" in str(out) and "outbound" in str(out), "safe: filing bugs (outbound) blocked")
    out = await m.mcp.call_tool("policy_status", {})
    check("Policy profile: safe" in str(out), "policy_status explains the rules to Claude")

    # ---- audit log
    setp()
    await m.mcp.call_tool("type_text", {"text": "hello", "devices": "emulator-5554"})
    await m.mcp.call_tool("test_accounts", {})
    rows = policy.recent(10)
    check(rows and rows[0]["tool"] in ("test_accounts", "type_text"), "every call is in the audit log")
    blocked = [r for r in policy.recent(50) if r["outcome"] == "blocked"]
    check(any(r["tool"] == "file_bug" for r in blocked), "blocked calls are logged with the reason")
    masked = policy._mask({"password": "hunter2", "note": "Authorization: Bearer abc.def", "pin": "1234", "ok": "fine"})
    check(masked["password"] == "•••" and "abc.def" not in masked["note"] and masked["pin"] == "•••"
          and masked["ok"] == "fine", "secrets are masked in the log")
    out = await m.mcp.call_tool("audit_log", {"limit": 5})
    check("type_text" in str(out) or "test_accounts" in str(out), "Claude can read the audit log")

    # ---- real devices: hidden by policy even when named
    from infinitebuild import fleet
    os.environ["FAKE_ADB_DEVICES"] = "emulator-5554,R58N12ABCDE"
    setp()
    named = await fleet.devices("R58N12ABCDE")
    check([d.serial for d in named] == ["R58N12ABCDE"], "standard: a real phone is used when named")
    setp("real_devices: false\n")
    named = await fleet.devices("all", include_real=True)
    check("R58N12ABCDE" not in [d.serial for d in named], "real_devices: false hides it even when asked for")
    del os.environ["FAKE_ADB_DEVICES"]

    # ---- links, updates, server
    from infinitebuild import share, updater
    setp("profile: safe\n")
    try:
        await share.create(public=True)
        ok = False
    except PermissionError:
        ok = True
    check(ok, "safe: no public share links (dashboard path too)")
    check("off by policy" in updater.check(force=True)["message"], "safe: no update checks")
    try:
        updater.apply(log=lambda *_: None)
        ok = False
    except RuntimeError as e:
        ok = "off by policy" in str(e)
    check(ok, "safe: updates refuse to install")
    from aiohttp.test_utils import TestClient, TestServer
    from infinitebuild import server, loop
    t = loop.open_ticket("Orders list empty")
    setp("profile: locked\n")
    async with TestClient(TestServer(server.make_app("tk"))) as c:
        H = {"Authorization": "Bearer tk"}
        r = await c.post(f"/api/v1/tickets/{t['id']}/check", json={"build": True}, headers=H)
        check(r.status == 403 and "blocked" in (await r.json())["error"], "server: REST calls follow the policy")
        os.environ["INFINITEBUILD_WEBHOOK_SECRET"] = "s"
        r = await c.post("/hooks/github", data=b"{}", headers={"X-GitHub-Event": "issues"})
        check(r.status == 403 and "policy" in (await r.json())["error"], "server: webhooks off under safe/locked")
    os.environ["INFINITEBUILD_AUTOPILOT"] = "echo {prompt}"
    check("off by policy" in server.autopilot(t), "autopilot off under safe/locked")
    del os.environ["INFINITEBUILD_AUTOPILOT"]
    check(any(r.get("via") == "rest" and r["outcome"] == "blocked" for r in policy.recent(20)),
          "server calls are audited too")
    setp()


asyncio.run(main())
print(f"\nALL {n} SAFETY CHECKS PASSED")
