#!/usr/bin/env python3
"""ib-compare: before/after proof for a ticket, with your own Maestro flows, on many devices at once.

    python ib_compare.py --flows .maestro/orders.yaml .maestro/smoke/ \
        --before main.apk --after pr.apk --title "PLAT-123 Orders list empty" --ticket-flows .maestro/orders.yaml

1. Finds the devices (every adb device and booted iOS simulator, or --devices).
2. BEFORE: installs the old build on every device in parallel, runs the flows (each device in parallel,
   one flow at a time per device), saving a screenshot after every step (--step-shots).
3. AFTER: the same with the new build.
4. Compares per flow and device: fixed (failed before, passes now), regression (passed before, fails
   now), still failing (not blamed on the change), slower, and screens that changed.
5. Writes report.html (before/after side by side, one file), pr.md (a PR comment), junit.xml and
   summary.json; exits 0 on PASS, 1 on FAIL.

PASS means no regressions, and every --ticket-flows flow passes after (proven if it failed before).

Single file, Python 3.9+ standard library only (Pillow, if installed, adds pixel-level change
highlighting). It runs only `maestro`, `adb`, `xcrun simctl` and the --before-cmd/--after-cmd you give
it, writes only to --out (and, with --step-shots, a temporary hidden copy of each flow next to it,
removed afterwards), and makes no network calls of its own.
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures as cf
import html
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

VERSION = "1.0.0"


# ================================================================== devices ===
def run(cmd: list[str], timeout: float = 600, cwd: str | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)


def adb_bin() -> str:
    return os.environ.get("IBC_ADB", "adb")


def find_devices() -> list[dict]:
    out = []
    if shutil.which(adb_bin()) or os.path.exists(adb_bin()):
        r = run([adb_bin(), "devices"], timeout=30)
        for line in r.stdout.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                out.append({"id": parts[0], "platform": "android"})
    if shutil.which("xcrun"):
        r = run(["xcrun", "simctl", "list", "devices", "booted", "-j"], timeout=30)
        try:
            for runtime, devs in json.loads(r.stdout).get("devices", {}).items():
                for d in devs:
                    if d.get("state") == "Booted":
                        out.append({"id": d["udid"], "platform": "ios", "name": d.get("name", "")})
        except ValueError:
            pass
    return out


def install(dev: dict, build: str, cmd: str, log) -> None:
    if cmd:
        c = cmd.format(device=shlex.quote(dev["id"]), platform=dev["platform"], build=shlex.quote(build or ""))
        # your own command, as you typed it; the filled-in values are shell-quoted
        r = subprocess.run(c, shell=True, capture_output=True, text=True, timeout=1800)  # nosec B602
        if r.returncode:
            raise RuntimeError(f"install command failed on {dev['id']}: {(r.stderr or r.stdout)[-400:]}")
        return
    if not build:
        return
    if dev["platform"] == "android":
        if not build.endswith(".apk"):
            return
        r = run([adb_bin(), "-s", dev["id"], "install", "-r", "-d", build], timeout=600)
    else:
        if not build.endswith((".app", ".ipa")):
            return
        r = run(["xcrun", "simctl", "install", dev["id"], build], timeout=600)
    if r.returncode or "Failure" in r.stdout:
        raise RuntimeError(f"installing {Path(build).name} on {dev['id']} failed: {(r.stderr or r.stdout)[-400:]}")
    log(f"  installed {Path(build).name} on {dev['id']}")


# ==================================================================== flows ===
def expand_flows(items: list[str]) -> list[Path]:
    flows: list[Path] = []
    for it in items:
        p = Path(it)
        if p.is_dir():
            flows += sorted(x for x in p.rglob("*.y*ml") if x.suffix in (".yaml", ".yml")
                            and x.name != "config.yaml" and not x.name.startswith(".ibc-"))
        elif p.exists():
            flows.append(p)
        else:
            raise FileNotFoundError(f"no flow at {it}")
    seen, out = set(), []
    for f in flows:
        k = f.resolve()
        if k not in seen:
            seen.add(k)
            out.append(f)
    return out


def instrument(flow: Path) -> tuple[Path, int]:
    """A hidden copy of the flow with a screenshot after every top-level command, next to the original
    so relative paths (runFlow, addMedia) still work. Returns (copy, number of steps)."""
    text = flow.read_text()
    lines_all = text.splitlines()
    if "---" in [l.strip() for l in lines_all]:
        i = [l.strip() for l in lines_all].index("---")
        head, body = "\n".join(lines_all[:i + 1]) + "\n", "\n".join(lines_all[i + 1:])
    else:
        head, body = "", text
    out, n = [], 0
    lines = body.splitlines()
    started = False
    for line in lines:
        if line.startswith("- ") and started:
            out.append(f"- takeScreenshot: ibc_step{n:02d}")
            n += 1
        if line.startswith("- "):
            started = True
        out.append(line)
    if started:
        out.append(f"- takeScreenshot: ibc_step{n:02d}")
        n += 1
    copy = flow.with_name(f".ibc-{flow.stem}-{os.getpid()}{flow.suffix}")
    copy.write_text(head + "\n".join(out) + "\n")
    return copy, n


def run_flow(dev: dict, flow: Path, out: Path, step_shots: bool, env: list[str], timeout: float) -> dict:
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    target, copy = flow, None
    if step_shots:
        copy, _ = instrument(flow)
        target = copy
    report = out / "report.xml"
    cmd = [os.environ.get("IBC_MAESTRO", "maestro"), "--device", dev["id"], "test", str(target.resolve()),
           "--format", "junit", "--output", str(report), "--test-output-dir", str(out)]
    for e in env:
        cmd += ["-e", e]
    t0 = time.monotonic()
    try:
        r = run(cmd, timeout=timeout, cwd=str(out))
        code, text = r.returncode, (r.stdout + r.stderr)
    except subprocess.TimeoutExpired:
        code, text = 124, f"timed out after {timeout}s"
    finally:
        if copy:
            copy.unlink(missing_ok=True)
    secs = round(time.monotonic() - t0, 1)
    failure = ""
    if report.exists():
        try:
            text = report.read_text(errors="replace")
            if "<!ENTITY" in text or "<!DOCTYPE" in text:
                raise ET.ParseError("entity declarations refused")
            for tc in ET.fromstring(text).iter("testcase"):  # nosec B314 - no DTD/entities (checked)
                f = tc.find("failure")
                if f is None:
                    f = tc.find("error")
                if f is not None:
                    failure = (f.get("message") or f.text or "").strip()
        except ET.ParseError:
            pass
    if code and not failure:
        tail = [l for l in text.strip().splitlines() if l.strip()]
        failure = tail[-1][:300] if tail else f"maestro exited {code}"
    shots = sorted({p.name: p for p in out.rglob("*.png")}.values(), key=lambda p: p.name)
    (out / "maestro.log").write_text(text)
    return {"device": dev["id"], "platform": dev["platform"], "flow": str(flow), "passed": code == 0,
            "failure": failure if code else "", "seconds": secs, "shots": [str(p) for p in shots],
            "dir": str(out)}


def run_phase(name: str, devices: list[dict], flows: list[Path], args, log) -> list[dict]:
    build = getattr(args, name) or ""
    cmd = getattr(args, f"{name}_cmd") or ""
    log(f"{name.upper()}: installing on {len(devices)} device(s)")
    with cf.ThreadPoolExecutor(len(devices)) as ex:
        list(ex.map(lambda d: install(d, build, cmd, log), devices))
    # which device runs which flow
    if args.mode == "split":
        plan = {d["id"]: [f for i, f in enumerate(flows) if i % len(devices) == k] for k, d in enumerate(devices)}
    else:
        plan = {d["id"]: list(flows) for d in devices}
    out = Path(args.out) / name

    def worker(dev):
        rows = []
        for f in plan[dev["id"]]:
            for rep in range(args.repeat if name == "after" and _is_target(f, args) else 1):
                tag = f"{_slug(f)}" + (f"-r{rep + 1}" if rep else "")
                rows.append(run_flow(dev, f, out / _slug(dev["id"]) / tag, args.step_shots, args.env, args.timeout))
                r = rows[-1]
                log(f"  {'✅' if r['passed'] else '❌'} {name} {dev['id']} {f.name} ({r['seconds']}s)"
                    + (f": {r['failure'][:120]}" if r["failure"] else ""))
        return rows
    t0 = time.monotonic()
    with cf.ThreadPoolExecutor(len(devices)) as ex:
        rows = [r for part in ex.map(worker, devices) for r in part]
    log(f"{name.upper()}: {sum(r['passed'] for r in rows)}/{len(rows)} passed in {time.monotonic() - t0:.0f}s")
    return rows


def _slug(x) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(x if not isinstance(x, Path) else x.with_suffix("")))[-80:].lstrip("._") or "flow"


def _is_target(flow: Path, args) -> bool:
    return any(Path(t).resolve() == flow.resolve() or Path(t).resolve() in flow.resolve().parents
               for t in (args.ticket_flows or []))


# ================================================================== compare ===
def pixel_change(a: str, b: str) -> float | None:
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return None
    try:
        ia, ib = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
        if ia.size != ib.size:
            ib = ib.resize(ia.size)
        d = ImageChops.difference(ia, ib).convert("L").point(lambda v: 255 if v > 24 else 0)
        return round(100.0 * d.histogram()[255] / (ia.size[0] * ia.size[1]), 2)
    except OSError:
        return None


def compare(before: list[dict], after: list[dict], args) -> dict:
    key = lambda r: (r["flow"], r["device"])  # noqa: E731
    b = {key(r): r for r in before}
    a_all: dict = {}
    for r in after:
        a_all.setdefault(key(r), []).append(r)
    rows = []
    for k, runs in sorted(a_all.items()):
        a = runs[0]
        flaky = len(runs) > 1 and any(not x["passed"] for x in runs) and any(x["passed"] for x in runs)
        a_passed = all(x["passed"] for x in runs)
        bb = b.get(k)
        if bb is None:
            state = "new" if a_passed else "new failing"
        elif bb["passed"] and a_passed:
            state = "passing"
        elif not bb["passed"] and a_passed:
            state = "fixed"
        elif bb["passed"] and not a_passed:
            state = "regression"
        else:
            state = "still failing"
        shots = []
        bshots = {Path(p).name: p for p in (bb or {}).get("shots", [])}
        for p in a["shots"]:
            name = Path(p).name
            pct = pixel_change(bshots[name], p) if name in bshots else None
            shots.append({"name": name, "before": bshots.get(name), "after": p, "changed": pct})
        slower = bool(bb and bb["passed"] and a_passed and bb["seconds"] > 3 and a["seconds"] > bb["seconds"] * 1.5)
        rows.append({"flow": a["flow"], "device": a["device"], "platform": a["platform"], "state": state,
                     "target": _is_target(Path(a["flow"]), args), "before": bb, "after": a, "runs": len(runs),
                     "flaky": flaky, "slower": slower, "shots": shots})
    regressions = [r for r in rows if r["state"] in ("regression", "new failing")]
    targets = [r for r in rows if r["target"]]
    target_fail = [r for r in targets if r["state"] not in ("fixed", "passing", "new")]
    proven = bool(targets) and all(r["state"] == "fixed" for r in targets)
    verdict = "PASS" if not regressions and not target_fail else "FAIL"
    return {"verdict": verdict, "proven": proven, "rows": rows, "regressions": len(regressions),
            "fixed": sum(r["state"] == "fixed" for r in rows), "still_failing": sum(r["state"] == "still failing" for r in rows),
            "flaky": sum(r["flaky"] for r in rows), "slower": sum(r["slower"] for r in rows),
            "targets": len(targets), "target_failing": len(target_fail)}


# =================================================================== output ===
ICON = {"fixed": "🟢 fixed", "regression": "🔴 regression", "still failing": "⚪ still failing",
        "passing": "✅ passing", "new": "✅ new", "new failing": "🔴 new, failing"}


def pr_markdown(res: dict, args) -> str:
    v = res["verdict"]
    devs = sorted({r["device"] for r in res["rows"]})
    md = [f"## {'✅' if v == 'PASS' else '❌'} Before/after: {v}" + (f" — {args.title}" if args.title else ""),
          f"{len({r['flow'] for r in res['rows']})} flow(s) × {len(devs)} device(s)"
          + (f" · ticket: {args.ticket_url}" if args.ticket_url else ""), ""]
    if res["targets"]:
        md.append("**Ticket flows:** " + ("failed before and pass now (proven) 🔴→🟢" if res["proven"] else
                  "pass now" if not res["target_failing"] else f"{res['target_failing']} still failing ❌"))
    md += ["", "| Flow | Device | Before | After | |", "|---|---|---|---|---|"]
    order = {"regression": 0, "new failing": 1, "fixed": 2, "still failing": 3, "new": 4, "passing": 5}
    for r in sorted(res["rows"], key=lambda r: (order[r["state"]], r["flow"], r["device"])):
        b = r["before"]
        bcell = "—" if not b else ("pass " if b["passed"] else "fail ") + f"{b['seconds']}s"
        md.append(f"| {Path(r['flow']).name}{' 🎫' if r['target'] else ''} | {r['device']} | {bcell} | "
                  f"{'pass' if r['after']['passed'] else 'fail'} {r['after']['seconds']}s | {ICON[r['state']]}"
                  + (" 🎲 flaky" if r["flaky"] else "") + (" 🐢 slower" if r["slower"] else "") + " |")
    fails = [r for r in res["rows"] if not r["after"]["passed"]]
    if fails:
        md += ["", "**Failures after the change**"] + [
            f"- `{Path(r['flow']).name}` on {r['device']}: {r['after']['failure'][:200]}" for r in fails[:15]]
    changed = [(r, s) for r in res["rows"] for s in r["shots"] if (s["changed"] or 0) >= 0.5]
    if changed:
        md += ["", f"**{len(changed)} screen(s) look different** — see report.html"]
    md.append(f"\n<sub>ib-compare {VERSION}: {res['regressions']} regression(s), {res['fixed']} fixed, "
              f"{res['still_failing']} already failing before (not blamed)</sub>")
    return "\n".join(md) + "\n"


def _img(path: str | None, w: int = 200) -> str:
    if not path or not Path(path).exists():
        return '<div class="none">—</div>'
    data = base64.b64encode(Path(path).read_bytes()).decode()
    return f'<img loading="lazy" width="{w}" src="data:image/png;base64,{data}">'


def html_report(res: dict, args) -> str:
    e = html.escape
    ok = res["verdict"] == "PASS"
    parts = [f"""<!doctype html><meta charset="utf-8"><title>{e(args.title or 'Before/after')}</title>
<style>body{{font:14px/1.5 -apple-system,Segoe UI,Inter,sans-serif;margin:0;background:#f6f7f9;color:#1d1f24}}
header{{background:#fff;border-bottom:1px solid #e3e5ea;padding:18px 26px}}h1{{font-size:19px;margin:4px 0}}
.v{{color:#fff;background:{'#1a7f4b' if ok else '#c4302b'};padding:2px 10px;border-radius:6px;font-weight:600}}
main{{padding:18px 26px;max-width:1300px}}.card{{background:#fff;border:1px solid #e3e5ea;border-radius:8px;padding:14px 16px;margin:0 0 14px}}
.row{{display:flex;gap:12px;flex-wrap:wrap;align-items:flex-start}}.pair{{display:flex;gap:6px;border:1px solid #eef0f3;border-radius:6px;padding:6px}}
.lbl{{font-size:11px;color:#888;font-weight:600}}.none{{width:200px;height:90px;background:#eef0f3;border-radius:6px;display:flex;align-items:center;justify-content:center;color:#999}}
img{{border-radius:6px;border:1px solid #e3e5ea}}.bad{{color:#c4302b}}.good{{color:#1a7f4b}}.muted{{color:#888}}</style>
<header><span class="v">{res['verdict']}</span> {'· proven 🔴→🟢' if res['proven'] else ''}
<h1>{e(args.title or 'Before/after')}</h1><div class="muted">{res['regressions']} regression(s) · {res['fixed']} fixed ·
{res['still_failing']} already failing before · {res['flaky']} flaky · {res['slower']} slower
{(' · ' + e(args.ticket_url)) if args.ticket_url else ''}</div></header><main>"""]
    order = {"regression": 0, "new failing": 1, "fixed": 2, "still failing": 3, "new": 4, "passing": 5}
    for r in sorted(res["rows"], key=lambda r: (order[r["state"]], r["flow"], r["device"])):
        b, a = r["before"], r["after"]
        parts.append(f'<div class="card"><b>{e(Path(r["flow"]).name)}</b>{" 🎫" if r["target"] else ""} on '
                     f'<b>{e(r["device"])}</b> — {ICON[r["state"]]}<div class="muted">before: '
                     f'{"—" if not b else ("passed" if b["passed"] else "failed: " + e(b["failure"][:200]))} · after: '
                     f'<span class="{"good" if a["passed"] else "bad"}">{"passed" if a["passed"] else "failed: " + e(a["failure"][:200])}</span></div>')
        if r["shots"]:
            parts.append('<div class="row">')
            for s in r["shots"]:
                ch = f" · {s['changed']}% changed" if s["changed"] is not None else ""
                parts.append(f'<div><div class="lbl">{e(s["name"])}{ch}</div><div class="pair">'
                             f'<div><div class="lbl">BEFORE</div>{_img(s["before"])}</div>'
                             f'<div><div class="lbl">AFTER</div>{_img(s["after"])}</div></div></div>')
            parts.append("</div>")
        parts.append("</div>")
    parts.append("</main>")
    return "".join(parts)


def junit(res: dict) -> str:
    from xml.sax.saxutils import escape, quoteattr
    rows = res["rows"]
    bad = [r for r in rows if r["state"] in ("regression", "new failing") or (r["target"] and not r["after"]["passed"])]
    out = [f'<?xml version="1.0" encoding="UTF-8"?>\n<testsuite name="ib-compare" tests="{len(rows)}" failures="{len(bad)}">']
    for r in rows:
        out.append(f'<testcase classname={quoteattr(Path(r["flow"]).name)} name={quoteattr(r["device"])} time="{r["after"]["seconds"]}">')
        if r in bad:
            out.append(f'<failure message={quoteattr(r["state"])}>{escape(r["after"]["failure"])}</failure>')
        out.append("</testcase>")
    out.append("</testsuite>")
    return "\n".join(out)


# ===================================================================== main ===
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ib-compare", description="Before/after proof with Maestro flows on many devices.")
    p.add_argument("--flows", nargs="+", required=True, help="flow files or folders")
    p.add_argument("--before", default="", help="old build: .apk / .app (or use --before-cmd)")
    p.add_argument("--after", default="", help="new build: .apk / .app (or use --after-cmd)")
    p.add_argument("--before-cmd", default="", help='install the old build yourself, e.g. "pnpm dev:run --device {device}"')
    p.add_argument("--after-cmd", default="", help="same for the new build; {device} {platform} {build} are filled in")
    p.add_argument("--devices", default="", help="comma-separated device ids (default: every adb device + booted iOS simulator)")
    p.add_argument("--mode", choices=["matrix", "split"], default="matrix",
                   help="matrix: every flow on every device; split: flows spread over devices (faster)")
    p.add_argument("--ticket-flows", nargs="*", default=[], help="the flows that prove the ticket: must pass after")
    p.add_argument("--repeat", type=int, default=1, help="run the ticket flows this many times after (flake guard)")
    p.add_argument("--step-shots", action="store_true", help="screenshot after every step, for side-by-side screens")
    p.add_argument("--env", action="append", default=[], help="KEY=VALUE passed to maestro -e (repeatable)")
    p.add_argument("--timeout", type=float, default=900, help="seconds per flow run")
    p.add_argument("--title", default="")
    p.add_argument("--ticket-url", default="")
    p.add_argument("--out", default="ib-compare")
    p.add_argument("--skip-before", action="store_true", help="only run AFTER (no comparison)")
    p.add_argument("--json", action="store_true", help="print summary.json to stdout (for agents)")
    p.add_argument("--version", action="version", version=VERSION)
    args = p.parse_args(argv)
    log = (lambda m: print(m, file=sys.stderr)) if args.json else print

    flows = expand_flows(args.flows)
    if not flows:
        p.error("no flows found")
    devices = ([{"id": d, "platform": "ios" if re.fullmatch(r"[0-9A-F-]{36}", d) else "android"}
                for d in args.devices.split(",") if d] if args.devices else find_devices())
    if not devices:
        p.error("no devices: start emulators/simulators or pass --devices")
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    log(f"ib-compare {VERSION}: {len(flows)} flow(s) on {len(devices)} device(s), {args.mode}")
    t0 = time.monotonic()
    before = [] if args.skip_before else run_phase("before", devices, flows, args, log)
    after = run_phase("after", devices, flows, args, log)
    res = compare(before, after, args)
    res.update(title=args.title, ticket_url=args.ticket_url, seconds=round(time.monotonic() - t0, 1),
               devices=[d["id"] for d in devices], flows=[str(f) for f in flows],
               report=str(out / "report.html"), pr=str(out / "pr.md"), junit=str(out / "junit.xml"))
    (out / "pr.md").write_text(pr_markdown(res, args))
    (out / "report.html").write_text(html_report(res, args))
    (out / "junit.xml").write_text(junit(res))
    (out / "summary.json").write_text(json.dumps(res, indent=2))
    if args.json:
        print(json.dumps({k: res[k] for k in ("verdict", "proven", "regressions", "fixed", "still_failing", "flaky",
                                              "slower", "target_failing", "seconds", "report", "pr", "junit")}))
    else:
        log(f"\n{res['verdict']}{' (proven: failed before, passes now)' if res['proven'] else ''}: "
            f"{res['regressions']} regression(s), {res['fixed']} fixed, {res['still_failing']} already failing, "
            f"{res['seconds']}s\nreport: {res['report']}\nPR comment: {res['pr']}")
    return 0 if res["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
