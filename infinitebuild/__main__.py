"""infinitebuild command line."""
from __future__ import annotations

import argparse
import asyncio
import json
import time
import os
import re
import sys
from pathlib import Path


def main() -> None:
    sys.exit(_main() or 0)


def _main():
    from .frontdoor import handoff
    handoff(sys.argv[1:])  # pip/pipx/Homebrew/Scoop installs run the managed, self-updating app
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
    sub.add_parser("open", help="open the dashboard in your browser")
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
    s = sub.add_parser("mcp", help="run the MCP server for Claude (stdio; --http to share it over the network)")
    s.add_argument("--http", action="store_true", help="serve over HTTP with a bearer token")
    s.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to accept other machines")
    s.add_argument("--port", type=int, default=8790)
    s.add_argument("--token", default=None)
    s = sub.add_parser("test", help='run tests in plain words: infinitebuild test checkout --on tablet')
    s.add_argument("tests", nargs="*", help="all (default), a file/folder, a tag or part of a test name")
    s.add_argument("--on", "--devices", dest="devices", default="", help='emulator, tablet, POS, iPhone, a device name...')
    s.add_argument("--project", default="")
    s.add_argument("--tags", default=None, help="only tests with these tags, e.g. payments,smoke")
    s.add_argument("--matrix", action="store_true", help="every test on every device")
    s.add_argument("--retries", type=int, default=1)
    s = sub.add_parser("history", help="when a test started failing and which commits changed in between")
    s.add_argument("test")
    s.add_argument("--tests", default="tests")
    s = sub.add_parser("flaky", help="tests that failed and then passed on retry")
    s.add_argument("--tests", default="tests")
    sub.add_parser("doctor", help="check everything InfiniteBuild needs, with fixes")
    s = sub.add_parser("connect", help="add InfiniteBuild to Cursor, Codex, Windsurf, VS Code, Gemini CLI, Claude desktop")
    s.add_argument("tools", nargs="*", help="default: every tool found on this computer")
    s = sub.add_parser("disconnect", help="remove InfiniteBuild from those tools")
    s.add_argument("tools", nargs="+")
    s = sub.add_parser("account", help="test accounts for ${account.NAME.FIELD} in tests")
    s.add_argument("action", choices=["set", "list", "remove"])
    s.add_argument("name", nargs="?")
    s.add_argument("field", nargs="?")
    s.add_argument("value", nargs="?")
    s = sub.add_parser("config", help="save a setting, e.g. bugs.github_repo owner/repo or bugs.linear_team ENG")
    s.add_argument("key", nargs="?")
    s.add_argument("value", nargs="?")
    s = sub.add_parser("export-maestro", help="convert InfiniteBuild YAML tests to Maestro flows")
    s.add_argument("tests", nargs="?", default="tests")
    s.add_argument("--out", default="maestro")
    s = sub.add_parser("share", help="a view-only link to watch devices live")
    s.add_argument("--devices", default="all")
    s.add_argument("--minutes", type=int, default=60)
    s.add_argument("--public", action="store_true", help="also make an internet link (needs cloudflared)")
    s = sub.add_parser("share-stop", help="stop a share link (or all of them)")
    s.add_argument("token", nargs="?", help="the first characters of the link's token; empty = all")
    s = sub.add_parser("setup", help="after pip/pipx/brew/scoop install: download the verified app and set up devices")
    s.add_argument("--devices", type=int, default=4, help="emulators to create (default 4)")
    sub.add_parser("defender-exclusions", help="Windows: stop Defender re-scanning the emulator and build folders (asks first)")
    sub.add_parser("where", help="which InfiniteBuild copy this command runs, and where the managed app is")
    s = sub.add_parser("self-update", help="update InfiniteBuild to the newest release")
    s.add_argument("--check", action="store_true", help="only say whether an update is available")
    s.add_argument("--rollback", action="store_true", help="go back to the previous version")
    s = sub.add_parser("connect-claude", help="install the Claude Code plugin; set what Claude may do without asking in this project")
    s.add_argument("--approve", choices=["standard", "none", "all"], default="standard",
                   help="standard: drive emulators + tests without asking, ask for anything outbound or host-level (default)")
    s.add_argument("--scope", choices=["project", "user"], default="project",
                   help="project: this folder's .claude/settings.local.json (default); user: every project")
    s.add_argument("--no-approve", action="store_true", help="same as --approve none")
    sub.add_parser("disconnect-claude", help="remove the Claude Code plugin and its approvals")
    sub.add_parser("connect-codex", help="add InfiniteBuild to OpenAI Codex (and the ChatGPT desktop app)")
    sub.add_parser("disconnect-codex", help="remove InfiniteBuild from OpenAI Codex")
    s = sub.add_parser("policy", help="show the safety policy, or set a profile: standard | safe | locked")
    s.add_argument("profile", nargs="?", choices=["standard", "safe", "locked"])
    s = sub.add_parser("freeze", help="stop every AI agent now (all tools refuse until you unfreeze)")
    s.add_argument("reason", nargs="*")
    sub.add_parser("unfreeze", help="let agents use InfiniteBuild again (only a person can do this)")
    sub.add_parser("approvals", help="list tool calls waiting for your OK")
    s = sub.add_parser("approve", help="approve a waiting tool call (needs a terminal: agents can't approve)")
    s.add_argument("id")
    s = sub.add_parser("deny", help="refuse a waiting tool call")
    s.add_argument("id")
    s = sub.add_parser("token", help="scoped, expiring API tokens for the server and MCP over HTTP")
    s.add_argument("action", choices=["create", "list", "revoke"])
    s.add_argument("name", nargs="?")
    s.add_argument("--scope", choices=["observe", "control", "admin"], default="control")
    s.add_argument("--expires", default="30d", help="e.g. 30m, 8h, 7d (max 90d)")
    s = sub.add_parser("posthog", help="PostHog events the apps under test send, forced flags, hold/forward")
    s.add_argument("action", choices=["events", "flags", "hold", "forward", "status", "replay"], nargs="?", default="status")
    s.add_argument("recording", nargs="?", help="replay: an exported recording file, or a recording id with --project")
    s.add_argument("--project", default="", help="replay: PostHog project id (with POSTHOG_PERSONAL_API_KEY)")
    s.add_argument("--host", default="https://eu.posthog.com", help="replay: https://eu.posthog.com or https://us.posthog.com")
    s.add_argument("--out", default="", help="replay: where to write the test (default tests/replay-<id>.yaml)")
    s.add_argument("--device", default="all")
    s.add_argument("--minutes", type=float, default=30)
    s.add_argument("--set", default="", help='flags as JSON, e.g. \'{"new-checkout": true}\'; empty clears')
    s = sub.add_parser("telemetry", help="anonymous usage statistics for InfiniteBuild (off unless you turn it on)")
    s.add_argument("action", choices=["status", "on", "off", "show"], nargs="?", default="status")
    s = sub.add_parser("canary", help="plant fake credentials that freeze everything if they ever leave")
    s.add_argument("action", choices=["create", "show"], nargs="?", default="show")
    sub.add_parser("security-check", help="check this machine's InfiniteBuild setup and score it")
    s = sub.add_parser("audit", help="show the latest tool calls from the audit log")
    s.add_argument("-n", type=int, default=40)
    s.add_argument("--tool", default="")
    s.add_argument("--verify", action="store_true", help="check the log hasn't been edited (hash chain)")
    sub.add_parser("version", help="print the version")
    s = sub.add_parser("ticket", help="the fix loop: open a ticket, look at 'before', check the fix ('after')")
    s.add_argument("action", choices=["open", "look", "check", "race", "shrink", "status", "close", "similar"])
    s.add_argument("--repeat", type=int, default=1, help="check: run the ticket test this many times (flake guard)")
    s.add_argument("args", nargs="*", help="open: the text or a GitHub issue URL; others: the ticket id")
    s.add_argument("--project", default="")
    s.add_argument("--kind", default="", choices=["", "bug", "gap", "feature"])
    s.add_argument("--steps", default="", help="look: a YAML list or a file of steps")
    s.add_argument("--app", default="")
    s.add_argument("--apk", default="", help="look/check: install this build first; race: comma-separated builds")
    s.add_argument("--build", action="store_true", help="check: build the ticket's project and install it")
    s.add_argument("--devices", "--on", dest="devices", default="all")
    s.add_argument("--no-suite", action="store_true")
    s.add_argument("--no-sweep", action="store_true")
    s.add_argument("--no-hunt", action="store_true")
    s.add_argument("--notes", default="")
    s.add_argument("--json", action="store_true", help="print the result as JSON")
    s = sub.add_parser("serve", help="server mode: REST API + job queue for AI agents and CI (see docs/SERVER.md)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8791)
    s.add_argument("--jobs", type=int, default=None, help="jobs at once (default INFINITEBUILD_MAX_JOBS or 2)")
    a = p.parse_args()

    if a.cmd == "policy":
        from . import policy
        if a.profile:
            f = policy.user_path()
            import yaml
            d = {}
            if f.exists():
                d = yaml.safe_load(f.read_text()) or {}
            d["profile"] = a.profile
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(yaml.safe_dump(d, sort_keys=False))
            print(f"set profile {a.profile} in {f}")
        print(policy.describe())
        pol = policy.load()
        if a.profile and pol["profile"] != a.profile:
            print(f"(a managed policy keeps it at {pol['profile']}: yours can only make it stricter)")
        return 0
    if a.cmd in ("freeze", "unfreeze", "approvals", "approve", "deny"):
        from . import policy
        if a.cmd == "freeze":
            policy.freeze(" ".join(a.reason) or "stopped from the command line", by="cli")
            print("🧊 Frozen: every InfiniteBuild tool now refuses. `infinitebuild unfreeze` to resume.")
        elif a.cmd == "unfreeze":
            if not sys.stdin.isatty():
                print("unfreeze needs a person at a terminal (or the dashboard)"); return 2
            print("unfrozen" if policy.unfreeze(by="cli") else "wasn't frozen")
        elif a.cmd == "approvals":
            rows = policy.pending_approvals()
            print("\n".join(f"{r['id']}  {r['at']}  {r['tool']}  {json.dumps(r['args'])[:120]}" for r in rows)
                  or "nothing waiting")
        else:
            if not sys.stdin.isatty():
                print("approving needs a person at a terminal (or the dashboard): agents can't approve themselves")
                return 2
            ok = policy.decide(a.id, a.cmd == "approve", by="cli")
            print(("approved " if a.cmd == "approve" else "denied ") + a.id if ok else f"no waiting request {a.id}")
            return 0 if ok else 1
        return 0
    if a.cmd == "posthog":
        from . import posthog
        if a.action == "events":
            print(posthog.describe(posthog.read(device=a.device, since=time.time() - a.minutes * 60)))
        elif a.action == "flags":
            now = posthog.set_flags(a.device, json.loads(a.set) if a.set else None)
            print(f"forced flags on {a.device}: {json.dumps(now)}" if now else f"forced flags cleared on {a.device}")
        elif a.action == "replay":
            from . import replay
            if not a.recording:
                print("usage: infinitebuild posthog replay <exported.json | recording-id --project N>"); return 2
            try:
                if Path(a.recording).exists():
                    evs, tag = replay.load_file(a.recording), Path(a.recording).stem
                else:
                    evs, tag = replay.fetch(a.recording, a.project, a.host), a.recording[:8]
                text = replay.to_yaml(evs, name=f"Replay {tag}", source=a.recording)
            except (RuntimeError, ValueError, OSError) as e:
                print(f"❌ {e}", file=sys.stderr); return 1
            from .policy import safe_output
            try:
                out = safe_output(a.out or f"tests/replay-{re.sub(r'[^A-Za-z0-9_-]', '_', tag)}.yaml", "tests")
            except PermissionError as e:
                print(f"❌ {e}", file=sys.stderr); return 1
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text)
            print(f"wrote {out} ({text.count(chr(10) + '  - ')} steps). Run it on a browser device: "
                  f"infinitebuild run {out} --devices web-0")
        elif a.action in ("hold", "forward"):
            if a.action == "forward" and not sys.stdin.isatty():
                print("sending test events on to PostHog is a person's choice: run this in a terminal"); return 2
            posthog.set_mode(a.action)
            print("test events stay on this computer (the app gets a normal answer)" if a.action == "hold"
                  else "test events are now also sent to your PostHog project")
        else:
            print(f"mode: {posthog.mode()}  ·  hosts: {', '.join(posthog.hosts())}  ·  "
                  f"events in the last hour: {len(posthog.read(since=time.time() - 3600))}")
        return 0
    if a.cmd == "telemetry":
        from . import telemetry
        if a.action == "on":
            if not sys.stdin.isatty():
                print("turning on usage statistics is a person's choice: run this in a terminal"); return 2
            print(telemetry.enable(True))
        elif a.action == "off":
            print(telemetry.enable(False))
        elif a.action == "show":
            print(json.dumps(telemetry.pending_payload(), indent=2))
        else:
            print(telemetry.status())
        return 0
    if a.cmd == "token":
        from . import tokens
        if a.action == "create":
            if not a.name:
                print("name it: infinitebuild token create ci-bot --scope control --expires 8h"); return 2
            t = tokens.create(a.name, a.scope, a.expires)
            print(f"{t}\n(shown once; {a.scope}, expires in {a.expires}. Send it as Authorization: Bearer <token>)")
        elif a.action == "revoke":
            print("revoked" if a.name and tokens.revoke(a.name) else "no such token")
        else:
            rows = tokens.listing()
            print("\n".join(f"{r['name']:<20} {r['scope']:<8} {'EXPIRED' if r['expired'] else str(r['expires_in_h']) + 'h left':<12}"
                            f" last used {r['last_used'] or 'never'}" for r in rows) or "no tokens")
        return 0
    if a.cmd == "canary":
        from . import dlp
        if a.action == "create":
            dlp.make_canaries()
            print("🐤 Canary credentials planted (also as the test account 'canary'). If any of them shows up in\n"
                  "something InfiniteBuild is asked to send out, or in an emulator's traffic, every agent is frozen.")
        else:
            c = dlp.canaries()
            print("\n".join(f"{k}: {v[:6]}…" for k, v in c.items()) or "no canaries yet: infinitebuild canary create")
        return 0
    if a.cmd == "security-check":
        from . import seccheck
        res = seccheck.run()
        print(seccheck.format(res))
        return 0 if res["score"] >= 80 else 1
    if a.cmd == "audit":
        from . import policy
        if a.verify:
            ok, msg = policy.verify_audit()
            print(("✅ " if ok else "❌ ") + msg)
            return 0 if ok else 1
        for r in reversed(policy.recent(a.n, a.tool)):
            print(f"{r.get('at', '')}  {r.get('via', ''):<4} {r.get('outcome', ''):<7} {r.get('tool', '')}  "
                  f"{json.dumps(r.get('args', {}))[:140]}" + (f"  — {r['why']}" if r.get("why") else ""))
        return 0
    if a.cmd == "serve":
        from .macapp import load_env
        load_env()
        from .server import serve, MAX_JOBS
        return serve(a.host, a.port, a.jobs or MAX_JOBS)
    if a.cmd == "ticket" and a.action in ("open", "status", "close", "similar"):
        from . import loop
        words = " ".join(a.args)
        if a.action == "open":
            import re as _re
            src = words if _re.match(r"^(https?://\S+|[\w.-]+/[\w.-]+#\d+|#?\d+)$", words.strip()) else ""
            t = loop.open_ticket("" if src else words, src, a.project, a.kind)
            print(json.dumps(t, indent=2, default=str) if a.json else loop.describe(t))
        elif a.action == "status":
            print(loop.status_text(words))
        elif a.action == "close":
            t = loop.close(words, a.notes)
            print(f"closed {t['id']}")
        else:
            print("\n".join(f"{r['id']} {r['match']:.0%} {r['title']}" for r in loop.similar(words, 5)) or "nothing similar")
        return 0

    if a.cmd == "mcp":
        from .macapp import load_env
        load_env()  # Android SDK / adb paths saved by the installer
        if a.http:
            from .mcp_server import serve_http
            return serve_http(a.host, a.port, a.token)
        from .mcp_server import main as m
        return m()
    if a.cmd == "doctor":
        from .doctor import report
        text, ok = report()
        print(text)
        return 0 if ok else 1
    if a.cmd in ("connect", "disconnect"):
        from . import clients
        if a.cmd == "connect":
            print(clients.connect(a.tools or None))
        else:
            print("\n".join(clients.disconnect_one(t) for t in a.tools))
        return 0
    if a.cmd == "account":
        from . import accounts
        if a.action == "list":
            n = accounts.names()
            print("\n".join(f"{k}: {', '.join(v)}" for k, v in n.items()) or "no test accounts yet")
        elif a.action == "set":
            if not (a.name and a.field and a.value is not None):
                print("usage: infinitebuild account set NAME FIELD VALUE")
                return 1
            accounts.set_value(a.name, a.field, a.value)
            print(f"saved; tests use it as ${{account.{a.name}.{a.field}}}")
        else:
            print("removed" if a.name and accounts.remove(a.name, a.field) else "not found")
        return 0
    if a.cmd == "config":
        from .images import load_config, save_config
        if not a.key:
            print(json.dumps(load_config(), indent=2))
        elif a.value is None:
            print(load_config().get(a.key, ""))
        else:
            save_config(**{a.key: a.value})
            print(f"{a.key} = {a.value}")
        return 0
    if a.cmd == "share-stop":
        from . import share
        toks = [t for t in share._load() if not a.token or t.startswith(a.token)]
        n = sum(share.revoke(t) for t in toks)
        print(f"stopped {n} share link(s)")
        return 0
    if a.cmd == "history":
        from . import history
        print(history.breaking_change(Path(a.tests), a.test))
        return 0
    if a.cmd == "flaky":
        from . import history
        f = history.flaky_tests(Path(a.tests))
        print("\n".join(f"{k}: flaky {v}x" for k, v in f.items()) or "no flaky tests recorded")
        return 0
    if a.cmd == "export-maestro":
        from .maestro import export_folder
        for line in export_folder(a.tests, a.out):
            print(line)
        return 0
    if a.cmd == "version":
        from . import __version__
        print(__version__)
        return 0
    if a.cmd == "setup":
        from .frontdoor import setup
        try:
            return setup(a.devices)
        except RuntimeError as e:
            print(f"❌ {e}", file=sys.stderr)
            return 1
    if a.cmd == "defender-exclusions":
        from .resources import defender_command, defender_paths
        if sys.platform != "win32":
            print("only needed on Windows"); return 0
        paths = defender_paths()
        if not paths:
            print("nothing to exclude yet (no Android SDK, emulator images or Gradle cache found)"); return 0
        print("Microsoft Defender scans every file as it's written. Emulators and Android builds write a lot,")
        print("so Defender uses CPU all the time. This excludes only these folders from real-time scanning:")
        for p in paths:
            print("  " + p)
        print("Files in them won't be scanned as they change; everything else stays protected.")
        if not sys.stdin.isatty():
            print("this is your decision: run it yourself in a terminal"); return 2
        if input("Add these exclusions? Windows will ask for admin rights. [y/N] ").strip().lower() not in ("y", "yes"):
            print("left as it was"); return 0
        import subprocess
        r = subprocess.run(defender_command(paths))
        print("done" if r.returncode == 0 else "Windows didn't add them (cancelled or blocked by your organisation)")
        return r.returncode
    if a.cmd == "where":
        from .frontdoor import where
        print(where())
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
    if a.cmd in ("connect-codex", "disconnect-codex"):
        from . import codex
        try:
            print(codex.connect() if a.cmd == "connect-codex" else codex.disconnect())
            return 0
        except RuntimeError as e:
            print(e)
            return 1
    if a.cmd in ("connect-claude", "disconnect-claude"):
        from . import claude_code
        try:
            print(claude_code.connect(approve="none" if a.no_approve else a.approve, scope=a.scope)
                  if a.cmd == "connect-claude" else claude_code.disconnect())
            return 0
        except RuntimeError as e:
            print(e)
            return 1
    sys.exit(asyncio.run(_run(a)) or 0)


async def _run(a) -> int:
    from . import fleet, network
    from .backends import get_backend
    import os
    backend_name = getattr(a, "backend", None) or __import__("infinitebuild.plat", fromlist=["x"]).default_backend()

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
    elif a.cmd == "test":
        what = " ".join(a.tests)
        if a.tags or a.matrix or a.retries != 1:
            from .agent import format_suite, run_suite
            from .easy import find_tests, project_root
            files, _, _ = find_tests(what, project_root(a.project))
            r = await run_suite(files, await fleet.devices(a.devices or "all"), "matrix" if a.matrix else "shard",
                                tags=a.tags, retries=a.retries)
            print(format_suite(r))
            return 1 if r["failed"] else 0
        from .mcp_server import test as _test
        out = await _test(what, a.devices, a.project)
        print(out[0])
        return 1 if "❌" in out[0] else 0
    elif a.cmd == "share":
        from .share import create
        print(await create(a.devices, a.minutes, a.public))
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
    elif a.cmd == "ticket":
        from . import loop
        from .fleet import devices as _devs
        tid = a.args[0] if a.args else ""
        devs = await _devs(a.devices)
        if a.action == "look":
            text, _ = await loop.look(tid, a.steps, devs, app=a.app or None, apk=a.apk, hunt=not a.no_hunt,
                                      suite=not a.no_suite)
            print(text)
            t = loop.get(tid)
            return 0 if t["status"] in ("reproduced", "gap confirmed") else 2
        if a.action == "check":
            text, _, r = await loop.check(tid, devs, apk=a.apk, build=a.build, suite=not a.no_suite,
                                          sweep=not a.no_sweep, repeat=a.repeat)
            print(json.dumps({k: r[k] for k in ("verdict", "confidence", "report", "pr", "junit")}) if a.json else text)
            return 0 if r["verdict"] == "PASS" else 1
        if a.action == "shrink":
            print((await loop.shrink(tid, devs))[0])
            return 0
        if a.action == "race":
            text, r = await loop.race(tid, [x for x in a.apk.split(",") if x], devs)
            print(text)
            return 0 if r["ranked"][0]["verdict"] == "PASS" else 1
    elif a.cmd == "open":
        from .dashboard import USERS, ask_app_to_show, local_url
        if ask_app_to_show():
            print("brought the InfiniteBuild app forward")
        else:
            import webbrowser
            url = (f"http://localhost:{os.environ.get('INFINITEBUILD_PORT', '8787')}/" if USERS else local_url())
            webbrowser.open(url)
            print("opened the dashboard in your browser")
    elif a.cmd == "dashboard":
        from .dashboard import start_dashboard
        await start_dashboard(a.port, a.host)
        from .dashboard import USERS, local_url
        print(f"dashboard on http://{a.host or 'localhost'}:{a.port}" if USERS else
              f"dashboard: {local_url(a.port)}  (or run: infinitebuild open)")
        await asyncio.Event().wait()
    return 0


if __name__ == "__main__":
    main()
