"""`infinitebuild security-check`: look at this machine's InfiniteBuild setup the way an attacker would,
and score it. Each finding says what to do about it. Claude can run it too (security_check tool)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
OUR_PORTS = {8787: "dashboard", 8790: "MCP over HTTP", 8791: "server API", 9100: "receipt printer"}


def _listening() -> list[tuple[str, int]]:
    """(address, port) of TCP listeners, from ss (Linux) or lsof (macOS)."""
    out = []
    try:
        if sys.platform.startswith("linux"):
            r = subprocess.run(["ss", "-ltnH"], capture_output=True, text=True, timeout=5)
            for line in r.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 4:
                    addr, _, port = parts[3].rpartition(":")
                    if port.isdigit():
                        out.append((addr.strip("[]"), int(port)))
        elif sys.platform == "darwin":
            r = subprocess.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"], capture_output=True, text=True, timeout=8)
            for line in r.stdout.splitlines()[1:]:
                m = re.search(r"TCP (\S+):(\d+) \(LISTEN\)", line)
                if m:
                    out.append((m.group(1).strip("[]"), int(m.group(2))))
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def run() -> dict:
    from . import __version__, policy, dlp, tokens
    checks: list[dict] = []

    def add(ok: bool | None, weight: int, title: str, fix: str = "", detail: str = ""):
        checks.append({"ok": ok, "weight": weight, "title": title, "fix": fix, "detail": detail})

    pol = policy.load(refresh=True)
    fz = policy.frozen()
    add(True, 0, f"policy profile: {pol['profile']}" + (f" — FROZEN: {fz.get('reason')}" if fz else ""))
    add(not pol["errors"], 10, "policy files read cleanly", "fix the policy file errors", "; ".join(pol["errors"]))

    ok, msg = policy.verify_audit()
    add(ok and pol["audit"], 15, "audit log on and untampered", "an entry was edited or removed: investigate"
        if not ok else "turn auditing back on in the managed policy", msg)

    if sys.platform != "win32" and HOME.exists():
        mode = HOME.stat().st_mode & 0o777
        add(mode & 0o077 == 0, 10, f"~/.infinitebuild private to you ({oct(mode)})", "chmod 700 ~/.infinitebuild")
        loose = [f.name for f in HOME.iterdir() if f.is_file() and f.stat().st_mode & 0o077
                 and f.name in ("server_token", "mcp_token", "tokens.json", "accounts.json", "audit.log",
                                "honeytokens.json")]
        add(not loose, 10, "secret files readable only by you", f"chmod 600 {' '.join(loose)}", ", ".join(loose))

    # network exposure
    wide = [(a, p) for a, p in _listening() if (p in OUR_PORTS or 8100 <= p <= 8299) and a in ("0.0.0.0", "::", "*")]  # nosec B104 - detecting, not binding
    users = bool(os.environ.get("INFINITEBUILD_USERS"))
    bad = [(a, p) for a, p in wide if not (p == 8787 and users) and p not in (8790, 8791)]
    add(not bad, 20, "nothing of InfiniteBuild's open to the whole network",
        "restart InfiniteBuild (0.6.1+ binds to localhost/the Docker bridge only)",
        ", ".join(f"{OUR_PORTS.get(p, 'capture proxy')} on {a}:{p}" for a, p in bad))
    for p in (8790, 8791):
        if any(pp == p for _, pp in wide):
            add(True, 0, f"{OUR_PORTS[p]} reachable from the network (token required)",
                detail="put HTTPS in front of it if it's reachable from outside")

    # tokens
    for f, label in (("server_token", "server token"), ("mcp_token", "MCP-over-HTTP token")):
        t = (HOME / f)
        if t.exists():
            add(len(t.read_text().strip()) >= 24, 10, f"{label} is long enough", f"delete {t} to make a new one")
    rows = tokens.listing()
    add(not any(r["expired"] for r in rows), 3, "no expired API tokens left around",
        "infinitebuild token revoke <name>", ", ".join(r["name"] for r in rows if r["expired"]))
    add(not any(r["scope"] == "admin" and r["expires_in_h"] > 24 * 30 for r in rows), 5,
        "no long-lived admin tokens", "use control/observe tokens, or shorter expiry")

    # Claude Code approvals
    try:
        from .claude_code import settings_file, TOOL_RULE
        allow = json.loads(settings_file().read_text()).get("permissions", {}).get("allow", [])
        add(TOOL_RULE not in allow, 10, "Claude Code: no global approve-everything rule",
            "infinitebuild connect-claude --approve none --scope user, then connect per project")
    except (OSError, ValueError):
        add(True, 0, "Claude Code settings not found (nothing approved globally)")

    # secrets at rest
    acc = HOME / "accounts.json"
    if acc.exists():
        try:
            plain = sum(1 for a in json.loads(acc.read_text()).values() for v in a.values() if v != {"in": "keychain"})
        except ValueError:
            plain = 0
        on_mac = sys.platform == "darwin"
        add(not (plain and on_mac), 5, "test-account secrets kept in the Keychain" if on_mac else
            "test-account secrets in a file only you can read", "python -c 'from infinitebuild import accounts; "
            "accounts.migrate_to_keychain()'", f"{plain} value(s) in the file")
    add(bool(dlp.canaries()), 5, "canary credentials planted (tripwire for leaks)", "infinitebuild canary create")

    # captured traffic and the dashboard
    flows = HOME / "network" / "flows.jsonl"
    if flows.exists():
        mb = flows.stat().st_size / 1e6
        add(mb < 200, 2, f"captured API traffic is small ({mb:.0f} MB)", "api_clear, or lower INFINITEBUILD_CAPTURE_DAYS")
    host = os.environ.get("INFINITEBUILD_HOST", "")
    add(not host or host in ("127.0.0.1", "localhost") or users, 10, "dashboard only on localhost unless logins are set",
        "unset INFINITEBUILD_HOST or set INFINITEBUILD_USERS")
    if users:
        weak = [u for u, p in (x.split(":", 1) for x in os.environ["INFINITEBUILD_USERS"].split(",") if ":" in x) if len(p) < 12]
        add(not weak, 10, "dashboard passwords at least 12 characters", "longer passwords for: " + ", ".join(weak))
    if os.environ.get("INFINITEBUILD_AUTOPILOT"):
        add(bool(os.environ.get("INFINITEBUILD_WEBHOOK_SECRET")) and len(os.environ.get("INFINITEBUILD_WEBHOOK_SECRET", "")) >= 20,
            10, "autopilot webhooks have a strong secret", "INFINITEBUILD_WEBHOOK_SECRET of 20+ random characters")
        add(os.environ.get("INFINITEBUILD_TRUST_ALL_ISSUES") != "1", 10, "autopilot only takes trusted issues",
            "unset INFINITEBUILD_TRUST_ALL_ISSUES")

    # this copy
    add(True, 0, f"InfiniteBuild {__version__}")
    try:
        from .updater import check
        st = check()
        if st.get("available"):
            add(False, 5, f"up to date (newer: {st.get('latest')})", "click Update (the download is verified)")
    except Exception:  # noqa: BLE001
        pass
    import shutil
    from . import telemetry, posthog
    add(True, 0, "usage statistics: " + (telemetry.why_off() or "on (anonymous counts only; see `infinitebuild telemetry show`)"))
    add(posthog.mode() == "hold", 1, "test analytics events stay on this computer (PostHog hold mode)",
        "run `infinitebuild posthog hold` unless you want test events in your real PostHog project")
    add(bool(shutil.which("gh")), 2, "GitHub CLI installed (updates also check signed build provenance)",
        "install gh to verify where each update was built")

    total = sum(c["weight"] for c in checks if c["ok"] is not None)
    got = sum(c["weight"] for c in checks if c["ok"])
    score = round(100 * got / total) if total else 100
    return {"score": score, "checks": checks}


def format(res: dict) -> str:
    lines = [f"🛡 InfiniteBuild security check: {res['score']}/100"]
    for c in sorted(res["checks"], key=lambda c: (c["ok"] is not False, -c["weight"])):
        icon = "✅" if c["ok"] else ("ℹ️" if c["ok"] is None or c["weight"] == 0 else "❌")
        lines.append(f"  {icon} {c['title']}" + (f" ({c['detail']})" if c["detail"] else "")
                     + (f"\n       → {c['fix']}" if c["ok"] is False and c["fix"] else ""))
    return "\n".join(lines)
