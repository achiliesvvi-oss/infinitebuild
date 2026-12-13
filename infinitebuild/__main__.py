"""infinitebuild command line."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys


def main() -> None:
    sys.exit(_main() or 0)


def _main():
    p = argparse.ArgumentParser(prog="infinitebuild", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("up", help="start Android devices, e.g. up phone:20,tablet:10,sunmi-t2s:5")
    s.add_argument("mix")
    s.add_argument("--backend", default=None, choices=["redroid", "avd"])
    s.add_argument("--watch", action="store_true", help="avd: keep running and restart crashed emulators")
    s = sub.add_parser("down", help="stop all Android devices")
    s.add_argument("--backend", default=None, choices=["redroid", "avd"])
    sub.add_parser("status", help="list devices")
    s = sub.add_parser("prepare", help="avd: cold boot once and save the fast-boot snapshot")
    s.add_argument("--avd", default=None)
    s = sub.add_parser("run", help="run a YAML test on the fleet")
    s.add_argument("test")
    s.add_argument("--devices", default="all")
    s = sub.add_parser("load", help="load test: every device runs a test N times at once")
    s.add_argument("test")
    s.add_argument("--devices", default="all")
    s.add_argument("--iterations", type=int, default=5)
    s.add_argument("--ramp", type=float, default=0)
    s = sub.add_parser("ci", help="run every test in a folder; writes junit.xml + summary.md, exit 1 on failure")
    s.add_argument("tests_dir", nargs="?", default="tests")
    s.add_argument("--devices", default="all")
    s.add_argument("--out", default="ci-results")
    s = sub.add_parser("explore", help="crawl an app, map its screens, generate tests")
    s.add_argument("package")
    s.add_argument("--device", default="0")
    s.add_argument("--max-screens", type=int, default=30)
    s = sub.add_parser("capture", help="start API capture on Android devices")
    s.add_argument("--devices", default="all")
    s.add_argument("--stop", action="store_true")
    s = sub.add_parser("api", help="API report for recorded calls")
    s.add_argument("--last", type=float, default=0, help="only the last N seconds")
    s = sub.add_parser("dashboard", help="run the dashboard on its own")
    s.add_argument("--port", type=int, default=8787)
    s.add_argument("--host", default=None)
    s = sub.add_parser("build-image", help="build an Android image with Google Play services and make it the default")
    s.add_argument("--gapps", action="store_true", required=True, help="add Google Play services")
    s.add_argument("--android", default="13.0.0", help="8.1.0 .. 13.0.0 (redroid-script limit)")
    s.add_argument("--variant", default="mindthegapps", choices=["mindthegapps", "litegapps", "opengapps"])
    s.add_argument("--arm-translation", action="store_true", help="x86 host: run ARM-only apps (forces Android 11)")
    s.add_argument("--no-verify", action="store_true")
    s.add_argument("--no-default", action="store_true", help="build only; don't make it the fleet default")
    s = sub.add_parser("image", help="show or set the default Android image")
    s.add_argument("set", nargs="?", help="image tag to make default")
    s = sub.add_parser("verify-image", help="boot one device from an image and check Google Play services")
    s.add_argument("image", nargs="?")
    s = sub.add_parser("gms", help="Google Play services status on devices")
    s.add_argument("--devices", default="all")
    s = sub.add_parser("lean", help="lean mode on/off (default on), memory per device, ephemeral storage")
    s.add_argument("state", nargs="?", choices=["on", "off"])
    s.add_argument("--memory", help="e.g. 900m, 1g")
    s.add_argument("--ephemeral", choices=["on", "off"], help="keep device data in RAM (zero disk)")
    sub.add_parser("usage", help="measured RAM / CPU / disk per device")
    s = sub.add_parser("pause", help="freeze devices to free CPU/RAM")
    s.add_argument("devices")
    s = sub.add_parser("resume", help="unfreeze devices (default: all)")
    s.add_argument("devices", nargs="?", default="all")
    s = sub.add_parser("update", help="push code changes to devices: JS reload, or fast rebuild only if native changed")
    s.add_argument("project", nargs="?", default=".")
    s.add_argument("--devices", default="all")
    s.add_argument("--force-build", action="store_true")
    s = sub.add_parser("optimize-gradle", help="add fast-build settings to android/gradle.properties")
    s.add_argument("project", nargs="?", default=".")
    s = sub.add_parser("verify", help="update the app + run tests sharded across devices; one report")
    s.add_argument("project", nargs="?", default=".")
    s.add_argument("--tests", default=None)
    s.add_argument("--devices", default="all")
    s.add_argument("--matrix", action="store_true", help="run every test on every device")
    s = sub.add_parser("watch", help="save a file -> app updates -> affected tests rerun (status in the dashboard)")
    s.add_argument("project", nargs="?", default=".")
    s.add_argument("--tests", default=None)
    s.add_argument("--devices", default="all")
    s = sub.add_parser("hunt", help="bug hunt: explore + stress-test on every device, unique crashes report")
    s.add_argument("package")
    s.add_argument("--minutes", type=float, default=10)
    s.add_argument("--devices", default="all")
    s.add_argument("--project", default=None)
    s = sub.add_parser("heal", help="write self-healed selector fixes back into the test files")
    s.add_argument("runs", nargs="?", default="runs")
    s = sub.add_parser("init-agent", help="add InfiniteBuild fast-loop instructions to your app's CLAUDE.md")
    s.add_argument("project", nargs="?", default=".")
    s.add_argument("--tests", default="tests")
    sub.add_parser("mcp", help="run the MCP server for Claude (stdio)")
    s = sub.add_parser("self-update", help="update InfiniteBuild to the newest release")
    s.add_argument("--check", action="store_true", help="only say whether an update is available")
    s.add_argument("--rollback", action="store_true", help="go back to the previous version")
    s = sub.add_parser("connect-claude", help="install the Claude Code plugin and pre-approve InfiniteBuild's tools")
    s.add_argument("--no-approve", action="store_true", help="install the plugin but keep asking before each tool")
    sub.add_parser("disconnect-claude", help="remove the Claude Code plugin and its pre-approval")
    sub.add_parser("version", help="print the version")
    a = p.parse_args()

    if a.cmd == "mcp":
        from .macapp import load_env
        load_env()  # Android SDK / adb paths saved by the installer
        from .mcp_server import main as m
        return m()
    if a.cmd == "version":
        from . import __version__
        print(__version__)
        return 0
    if a.cmd == "self-update":
        from . import updater
        try:
            if a.check:
                st = updater.check(force=True)
                print(st["message"] + (f"\n\n{st['notes']}" if st.get("available") and st.get("notes") else ""))
                return 0
            r = updater.rollback() if a.rollback else updater.apply()
            print(f"InfiniteBuild {r['from']} → {r['to']}. Restart the app (or it restarts itself from the menu bar).")
            return 0
        except RuntimeError as e:
            print(e)
            return 1
    if a.cmd in ("connect-claude", "disconnect-claude"):
        from . import claude_code
        try:
            print(claude_code.connect(approve=not a.no_approve) if a.cmd == "connect-claude" else claude_code.disconnect())
            return 0
        except RuntimeError as e:
            print(e)
            return 1
    sys.exit(asyncio.run(_run(a)) or 0)


async def _run(a) -> int:
    from . import fleet, network
    from .backends import get_backend
    import os
    backend_name = getattr(a, "backend", None) or os.environ.get("INFINITEBUILD_BACKEND", "redroid")

    if a.cmd == "up":
        from .profiles import parse_mix
        b = get_backend(backend_name)
        for profile, n in parse_mix(a.mix):
            if profile.startswith("ios-"):
                from .ios import IOSBackend
                res = await IOSBackend().up(n, profile=profile.removeprefix("ios-"))
                print(f"{profile}: {sum(isinstance(r, str) for r in res)}/{n} up")
                for r in res:
                    if isinstance(r, BaseException):
                        print("  error:", r)
                continue
            if profile.startswith("web-"):
                print(f"{profile}: web devices live inside the MCP server; start them from Claude or the dashboard")
                continue
            res = await b.up(n, start_index=-1, profile=profile)
            ok = [r for r in res if isinstance(r, str)]
            print(f"{profile}: {len(ok)}/{n} up")
            for r in res:
                if isinstance(r, BaseException):
                    print("  error:", r)
        if a.watch and backend_name == "avd":
            print("watchdog running (Ctrl-C to stop)")
            await b.watchdog()
    elif a.cmd == "down":
        print("stopped", await get_backend(backend_name).down(), "Android")
        from .ios import IOSBackend, available
        if available():
            print("stopped", await IOSBackend().down(), "iOS")
    elif a.cmd == "prepare":
        b = get_backend("avd", avd=a.avd)
        await b.prepare()
        print(f"snapshot '{b.SNAPSHOT}' saved for AVD '{b.avd}'")
    elif a.cmd == "status":
        from .mcp_server import fleet_status
        print(await fleet_status())
    elif a.cmd == "run":
        from .testrunner import run_test
        s = await run_test(a.test, await fleet.devices(a.devices))
        print(f"{s['test']}: {s['passed']}/{s['devices']} passed in {s['wall_seconds']}s -> {s['run_dir']}")
        for r in s["results"]:
            if not r["passed"]:
                print(f"  FAIL {r['serial']} step {r['failed_step']} {r['step']}: {r['error']}")
        if s["api"]["calls"]:
            print(network.format_report(s["api"], 15))
        return 1 if s["failed"] else 0
    elif a.cmd == "load":
        from .testrunner import load_test
        s = await load_test(a.test, await fleet.devices(a.devices), a.iterations, a.ramp)
        print(json.dumps({k: s[k] for k in ("test", "devices", "runs", "passed", "wall_seconds")}))
        for t in s["timeline"]:
            print(f"t+{t['t']}s {t['rps']} req/s p50 {t['p50_ms']}ms p95 {t['p95_ms']}ms err {t['error_pct']}%")
        print(network.format_report(s["api"], 15))
    elif a.cmd == "ci":
        from .ci import run_suite
        r = await run_suite(a.tests_dir, await fleet.devices(a.devices), a.out)
        print(open(f"{r['out_dir']}/summary.md").read())
        return 1 if r["failed"] else 0
    elif a.cmd == "explore":
        from .mcp_server import explore_app
        print(await explore_app(a.package, a.device, a.max_screens))
    elif a.cmd == "capture":
        devs = [d for d in await fleet.devices(a.devices) if not fleet.is_web(d)]
        if a.stop:
            await network.stop(devs)
            print("stopped")
        else:
            print("\n".join(await network.start(devs)))
    elif a.cmd == "api":
        import time
        print(network.format_report(network.report(
            network.read_flows(since=time.time() - a.last if a.last else 0))))
    elif a.cmd == "build-image":
        from .images import build_gapps_image
        r = await build_gapps_image(a.android, a.variant, a.arm_translation or None,
                                    not a.no_verify, not a.no_default)
        print(json.dumps({k: v for k, v in r.items() if k != "verify"}, indent=1))
        return 0 if r.get("verify", {}).get("passed", True) else 1
    elif a.cmd == "image":
        from .images import default_image, save_config
        if a.set:
            save_config(redroid_image=a.set)
        print(default_image())
    elif a.cmd == "verify-image":
        from .images import default_image, verify_image
        r = await verify_image(a.image or default_image())
        return 0 if r.get("passed") else 1
    elif a.cmd == "gms":
        from .mcp_server import play_services_status
        print(await play_services_status(a.devices))
    elif a.cmd == "lean":
        from .images import load_config, save_config
        changes = {}
        if a.state:
            changes["lean"] = a.state == "on"
        if a.memory:
            changes["memory"] = a.memory
        if a.ephemeral:
            changes["ephemeral"] = a.ephemeral == "on"
        cfg = save_config(**changes) if changes else load_config()
        print(f"lean={cfg.get('lean', True)} memory={cfg.get('memory', '1g' if cfg.get('lean', True) else '2g')} "
              f"ephemeral={cfg.get('ephemeral', False)}  (applies to devices started from now on)")
    elif a.cmd == "usage":
        from .mcp_server import fleet_usage
        print(await fleet_usage())
    elif a.cmd == "pause":
        from .mcp_server import fleet_pause
        print(await fleet_pause(a.devices))
    elif a.cmd == "resume":
        from .mcp_server import fleet_resume
        print(await fleet_resume(a.devices))
    elif a.cmd == "update":
        from .mcp_server import app_update
        print(await app_update(a.project, a.devices, a.force_build))
    elif a.cmd == "optimize-gradle":
        from .mcp_server import optimize_gradle
        print(await optimize_gradle(a.project))
    elif a.cmd == "verify":
        from .agent import verify
        text, _ = await verify(a.project, a.tests, await fleet.devices(a.devices), "matrix" if a.matrix else "shard")
        print(text)
        return 1 if "❌" in text else 0
    elif a.cmd == "watch":
        from .agent import watch
        await watch(a.project, a.tests, a.devices)
    elif a.cmd == "hunt":
        from .mcp_server import bug_hunt
        print(await bug_hunt(a.package, a.devices, a.minutes, a.project or ""))
    elif a.cmd == "heal":
        from .agent import apply_heals
        print("\n".join(apply_heals(a.runs)) or "nothing to update")
    elif a.cmd == "init-agent":
        from .agent import init_agent
        print("updated", init_agent(a.project, a.tests))
    elif a.cmd == "dashboard":
        from .dashboard import start_dashboard
        await start_dashboard(a.port, a.host)
        print(f"dashboard on http://{a.host or 'localhost'}:{a.port}")
        await asyncio.Event().wait()
    return 0


if __name__ == "__main__":
    main()
