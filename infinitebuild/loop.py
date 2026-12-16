"""The ticket loop: a bug, issue or feature request comes in, an AI agent looks at how the app
behaves now on real emulators ("before"), builds a fix, then InfiniteBuild proves the fix on fresh
devices and compares it with before ("after").

    open  -> ticket from plain text or a GitHub issue; kind (bug / gap / feature), acceptance
             criteria, quoted screen texts, and similar past tickets with how they were fixed
    look  -> runs the agent's steps (how to get there + what should be true) on every device,
             screenshot + screen text after every step, crashes, failed API calls. Saves the steps
             as tests/tickets/<id>.yaml. For a bug the steps should FAIL now: that failure is the
             proof the test catches the bug. If it doesn't fail, it hunts for conditions where it
             does (slow network, dark mode, large text, landscape, right-to-left).
    check -> installs the new build, runs the ticket test on fresh devices (must pass), the whole
             test suite (anything that passed before and fails now is a regression), the ticket
             test under every condition, and compares screenshots, crashes, API errors and speed
             with before. Verdict PASS/FAIL, a confidence score, an HTML report with before/after
             side by side, JUnit XML and a PR comment. Failed attempts are counted; after
             max_attempts the ticket says it needs a human.
    race  -> checks several candidate builds at once on separate devices and ranks them.
    close -> remembers what fixed it, so the next similar ticket starts with that hint.
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
MAX_ATTEMPTS = int(os.environ.get("INFINITEBUILD_MAX_ATTEMPTS", "5"))

# conditions a bug often hides behind: (label, apply, undo)
CONDITIONS = {
    "slow network": ("network:slow3g", "network:good"),
    "dark mode": ("shell:cmd uimode night yes", "shell:cmd uimode night no"),
    "large text": ("shell:settings put system font_scale 1.6", "shell:settings put system font_scale 1.0"),
    "landscape": ("shell:settings put system accelerometer_rotation 0; settings put system user_rotation 1",
                  "shell:settings put system user_rotation 0"),
    "right-to-left": ("shell:settings put global debug.force_rtl 1", "shell:settings put global debug.force_rtl 0"),
}
WEB_CONDITIONS = {"slow network"}

BUG_WORDS = ("bug", "crash", "broken", "error", "fails", "failing", "doesn't", "does not", "can't", "cannot",
             "wrong", "not working", "freez", "stuck", "missing", "disappear", "exception", "500", "blank")
GAP_WORDS = ("should also", "also show", "missing option", "doesn't let", "no way to", "only shows", "add support",
             "improve", "extend", "allow", "let me", "lets me")
FEATURE_WORDS = ("feature", "add ", "new ", "would like", "request", "please add", "support for", "ability to",
                 "as a user", "i want")
STOP = set("a an the and or to of in on for is it this that with as be are was were i we you my our at by "
           "from when then if so not no do does can will should would".split())


# ==================================================================== storage ===
def _root(project: str | Path | None = None) -> Path:
    if project:
        return Path(project).expanduser().resolve() / ".infinitebuild" / "tickets"
    return HOME / "tickets"


def _index() -> Path:
    return HOME / "tickets_index.json"


def _load_index() -> dict:
    try:
        return json.loads(_index().read_text())
    except (OSError, ValueError):
        return {}


def _save_index(d: dict) -> None:
    _index().parent.mkdir(parents=True, exist_ok=True)
    tmp = _index().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2))
    tmp.replace(_index())


TICKET_ID = re.compile(r"^T\d{4}-[0-9a-f]{4}$")


def _safe_id(tid: str) -> str:
    """Ticket ids come from URLs and agents: only our own format reaches a file path."""
    tid = (tid or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9-]{1,32}", tid):
        raise KeyError(f"no ticket {tid[:40]!r}")
    return tid


def folder(tid: str) -> Path:
    tid = _safe_id(tid)
    idx = _load_index()
    if tid in idx:
        return Path(idx[tid]["folder"])
    hits = [k for k in idx if k.endswith(tid) or k.lower() == tid.lower()]
    if len(hits) == 1:
        return Path(idx[hits[0]]["folder"])
    # a ticket committed with the app (CI machines, other servers)
    for base in (os.environ.get("INFINITEBUILD_PROJECT"), os.getcwd()):
        if base and TICKET_ID.match(tid) and (Path(base) / ".infinitebuild" / "tickets" / tid / "ticket.json").exists():
            f = Path(base).resolve() / ".infinitebuild" / "tickets" / tid
            t = json.loads((f / "ticket.json").read_text())
            t["folder"], t["project"] = str(f), str(Path(base).resolve())
            save(t)
            return f
    raise KeyError(f"no ticket {tid!r} (open one with ticket_open; ticket_status lists them)")


def get(tid: str) -> dict:
    return json.loads((folder(tid) / "ticket.json").read_text())


def save(t: dict) -> dict:
    f = Path(t["folder"])
    f.mkdir(parents=True, exist_ok=True)
    t["updated"] = time.time()
    (f / "ticket.json").write_text(json.dumps(t, indent=2))
    idx = _load_index()
    idx[t["id"]] = {"folder": str(f), "title": t["title"], "kind": t["kind"], "status": t["status"],
                    "words": sorted(_words(t["title"] + " " + t.get("body", "")))[:200],
                    "fix": t.get("fix"), "project": t.get("project", ""), "updated": t["updated"]}
    _save_index(idx)
    return t


def all_tickets() -> list[dict]:
    idx = _load_index()
    return sorted(({"id": k, **v} for k, v in idx.items()), key=lambda x: -x.get("updated", 0))


# ===================================================================== intake ===
def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9#]+", text.lower()) if len(w) > 2 and w not in STOP}


def classify(text: str, labels: list[str] | None = None) -> str:
    labels = [l.lower() for l in (labels or [])]
    if any(l in ("bug", "defect", "regression", "crash") for l in labels):
        return "bug"
    if any(l in ("enhancement", "improvement") for l in labels):
        return "gap"
    if any(l in ("feature", "feature request", "new feature") for l in labels):
        return "feature"
    t = " " + text.lower() + " "
    bug = sum(w in t for w in BUG_WORDS)
    gap = sum(w in t for w in GAP_WORDS)
    feat = sum(w in t for w in FEATURE_WORDS)
    if bug and bug >= max(gap, feat):
        return "bug"
    if gap and gap >= feat:
        return "gap"
    return "feature" if feat else "bug"


def criteria(text: str) -> list[str]:
    """Acceptance criteria: checkbox items, Given/When/Then lines, 'should/must/expected' sentences."""
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip().lstrip("-*•").strip()
        line = re.sub(r"^\[[ xX]\]\s*", "", line)
        if not line or len(line) > 220:
            continue
        low = line.lower()
        if (raw.strip().startswith(("- [", "* [")) or low.startswith(("given ", "when ", "then ", "and ")) or
                re.search(r"\b(should|must|expected|expect|needs to|has to)\b", low)):
            out.append(line)
    if not out:
        for s in re.split(r"(?<=[.!?])\s+", text):
            if re.search(r"\b(should|must|expected)\b", s.lower()):
                out.append(s.strip())
    seen, uniq = set(), []
    for c in out:
        if c.lower() not in seen:
            seen.add(c.lower())
            uniq.append(c)
    return uniq[:20]


def screen_hints(text: str) -> list[str]:
    """Texts in quotes are usually what's on the screen ("Pay now", 'Orders')."""
    q = re.findall(r"[\"“']([^\"”'\n]{2,40})[\"”']", text)
    return list(dict.fromkeys(x.strip() for x in q if x.strip()))[:12]


def similar(text: str, limit: int = 3, exclude: str = "") -> list[dict]:
    want = _words(text)
    if not want:
        return []
    scored = []
    for tid, v in _load_index().items():
        if tid == exclude:
            continue
        have = set(v.get("words", []))
        if not have:
            continue
        score = len(want & have) / len(want | have)
        if score >= 0.12:
            scored.append((score, tid, v))
    scored.sort(key=lambda x: -x[0])
    return [{"id": tid, "title": v["title"], "status": v["status"], "match": round(s, 2), "fix": v.get("fix")}
            for s, tid, v in scored[:limit]]


def _origin_repo(folder: str) -> str:
    try:
        r = subprocess.run(["git", "-C", folder, "remote", "get-url", "origin"], capture_output=True, text=True,
                           timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", r.stdout.strip())
    return m.group(1).lower() if m else ""


def _gh_issue(source: str) -> dict | None:
    m = (re.match(r"https?://github\.com/([^/]+/[^/]+)/issues/(\d+)", source) or
         re.match(r"([\w.-]+/[\w.-]+)#(\d+)$", source) or re.match(r"()#?(\d+)$", source))
    if not m:
        return None
    repo, num = m.group(1), m.group(2)
    if repo:
        ok = {r.strip().lower() for r in os.environ.get("INFINITEBUILD_ISSUE_REPOS", "").split(",") if r.strip()}
        ok |= {_origin_repo(p) for p in (os.environ.get("INFINITEBUILD_PROJECT", ""), os.getcwd()) if p}
        if repo.lower() not in ok:
            # the server's GitHub login may reach private repositories the caller can't
            raise ValueError(f"issues from {repo} aren't allowed here; list it in INFINITEBUILD_ISSUE_REPOS")
    cmd = ["gh", "issue", "view", num, "--json", "number,title,body,labels,url"] + (["--repo", repo] if repo else [])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"couldn't read the issue with the GitHub CLI: {e}") from e
    if r.returncode:
        raise RuntimeError(f"couldn't read the issue: {r.stderr.strip()[:300]}")
    d = json.loads(r.stdout)
    return {"title": d["title"], "body": d.get("body") or "", "labels": [l["name"] for l in d.get("labels", [])],
            "url": d.get("url", ""), "ref": f"{repo + '#' if repo else '#'}{d['number']}"}


def open_ticket(text: str = "", source: str = "", project: str = "", kind: str = "", title: str = "",
                labels: list[str] | None = None) -> dict:
    issue = _gh_issue(source.strip()[:300]) if source else None
    body = ((issue or {}).get("body") or text)[:20000]   # tickets are untrusted text: keep regex work bounded
    title = (title or (issue or {}).get("title") or (text.strip().splitlines() or ["Untitled"])[0])[:200]
    labels = labels or (issue or {}).get("labels", [])
    k = kind or classify(title + "\n" + body, labels)
    proj = str(Path(project).expanduser().resolve()) if project else ""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "ticket"
    import secrets as _secrets
    digest = _secrets.token_hex(2)
    tid = f"T{time.strftime('%m%d')}-{digest}"
    t = {"id": tid, "slug": slug, "title": title, "body": body, "kind": k, "labels": labels,
         "source": (issue or {}).get("url") or source, "issue": (issue or {}).get("ref", ""),
         "criteria": criteria(title + "\n" + body), "hints": screen_hints(title + "\n" + body),
         "project": proj, "folder": str(_root(proj) / tid), "status": "open", "attempts": 0,
         "created": time.time(), "events": [{"at": time.time(), "what": "opened"}]}
    t["similar"] = similar(title + " " + body, exclude=tid)
    return save(t)


def describe(t: dict) -> str:
    lines = [f"🎫 {t['id']}: {t['title']}  [{t['kind']}, {t['status']}, attempt {t['attempts']}]"]
    if t.get("source"):
        lines.append(f"   from {t['source']}")
    if t.get("criteria"):
        lines.append("   done when:")
        lines += [f"     - {c}" for c in t["criteria"]]
    if t.get("hints"):
        lines.append("   screen texts mentioned: " + ", ".join(f'"{h}"' for h in t["hints"]))
    for s in t.get("similar", []):
        fix = s.get("fix") or {}
        lines.append(f"   🧠 similar to {s['id']} ({s['match']:.0%}): {s['title']} [{s['status']}]"
                     + (f" — fixed by: {fix.get('notes', '')[:120]}" if fix.get("notes") else "")
                     + (f" (files: {', '.join(fix.get('files', [])[:5])})" if fix.get("files") else ""))
    return "\n".join(lines)


# =================================================================== evidence ===
def _steps(steps) -> list:
    if isinstance(steps, str):
        import yaml
        s = steps.strip()
        if not s:
            return []
        p = Path(s).expanduser()
        if len(s) < 400 and "\n" not in s and s.endswith((".yaml", ".yml")) and p.is_file():
            from .policy import check_project
            check_project(str(p.resolve().parent))
            data = yaml.safe_load(p.read_text())
            return data.get("steps", []) if isinstance(data, dict) else data
        data = yaml.safe_load(s)
        return data.get("steps", data) if isinstance(data, dict) else data
    return list(steps or [])


def ticket_test(t: dict) -> Path:
    base = Path(t["project"]) / "tests" if t.get("project") else Path(t["folder"])
    return base / "tickets" / f"{t['id']}.yaml"


def _write_test(t: dict, steps: list, app: str | None) -> Path:
    import yaml
    p = ticket_test(t)
    p.parent.mkdir(parents=True, exist_ok=True)
    spec = {"name": f"{t['id']}: {t['title']}", "tags": ["ticket", t["id"].lower()], "steps": steps}
    if app:
        spec["app"] = app
    head = f"# {t['kind']} ticket {t['id']}" + (f" ({t['source']})" if t.get("source") else "") + "\n"
    head += "".join(f"# done when: {c}\n" for c in t.get("criteria", []))
    p.write_text(head + yaml.safe_dump(spec, sort_keys=False, allow_unicode=True))
    return p


async def _cond(dev, how: str) -> None:
    kind, _, arg = how.partition(":")
    if kind == "network":
        from . import network
        network.set_conditions([dev.serial], preset=arg)
    elif kind == "shell" and not dev.serial.startswith(("web-", "ios-")):
        await dev.shell(arg)


async def _is_real(dev) -> bool:
    try:
        from .realdev import info, maybe_real
        return maybe_real(dev.serial) and bool((await info(dev)).get("real"))
    except Exception:  # noqa: BLE001
        return False


async def capture(dev, spec: dict, out: Path, condition: str = "") -> dict:
    """Run the steps one by one: screenshot + screen texts after each, stop at the first failure."""
    from .testrunner import DeviceResult, run_step, resolve_secrets, mask_secrets
    from . import network
    out.mkdir(parents=True, exist_ok=True)
    res = DeviceResult(serial=dev.serial)
    rec = {"serial": dev.serial, "condition": condition or "normal", "passed": False, "failed_step": None,
           "error": None, "steps": [], "crashes": [], "api_errors": [], "seconds": 0.0}
    wall0, t0 = time.time(), time.monotonic()
    res.__dict__["_t0"] = wall0
    undo = None
    try:
        await dev.clear_logs()
    except Exception:  # noqa: BLE001
        pass
    try:
        if condition:
            apply_, undo = CONDITIONS[condition]
            await _cond(dev, apply_)
        if spec.get("clear_data") and spec.get("app") and not dev.serial.startswith("web-"):
            await dev.clear_app(spec["app"])
        for n, step in enumerate(spec["steps"]):
            s0 = time.monotonic()
            row = {"n": n, "step": step, "ok": False, "ms": 0, "shot": None, "texts": []}
            rec["steps"].append(row)
            rec["failed_step"] = n
            await run_step(dev, resolve_secrets(step), spec, out, res)
            row["ok"], row["ms"] = True, int((time.monotonic() - s0) * 1000)
            await _snap_into(dev, out, row)
        rec["passed"], rec["failed_step"] = True, None
    except Exception as e:  # noqa: BLE001
        rec["error"] = mask_secrets(f"{type(e).__name__}: {e}")
        if rec["steps"]:
            rec["steps"][-1]["ms"] = int((time.monotonic() - s0) * 1000)
            await _snap_into(dev, out, rec["steps"][-1])
    finally:
        if undo:
            try:
                await _cond(dev, undo)
            except Exception:  # noqa: BLE001
                pass
        from .testrunner import clear_test_flags
        clear_test_flags(dev, res)
    try:
        rec["crashes"] = await dev.crashes(spec.get("app"))
    except Exception:  # noqa: BLE001
        pass
    if rec["crashes"]:
        m = re.search(r"((?:[\w$]+\.)+[\w$]*(?:Exception|Error)[^\n]*)", rec["crashes"][-1])
        what = m.group(1).strip() if m else "crash"
        rec["error"] = f"APP CRASHED: {what}" + (f" (then: {rec['error']})" if rec["error"] else "")
        rec["passed"] = False
    from . import posthog
    rec["analytics"] = [{"event": e["event"], "properties": {k: v for k, v in (e.get("properties") or {}).items()
                                                             if not str(k).startswith("$")}}
                        for e in posthog.read(device=dev.serial, since=wall0)][:300]
    flows = network.read_flows(device=dev.serial, since=wall0)
    rec["api_calls"] = len(flows)
    rec["api_errors"] = [f"{r['status'] or r['error']} {r['method']} {r['url'][:160]}"
                         for r in flows if r["error"] or (r["status"] or 0) >= 400][:25]
    rec["seconds"] = round(time.monotonic() - t0, 2)
    for row in rec["steps"]:  # test-account values that showed up on screen never reach disk
        row["texts"] = [mask_secrets(x) for x in row.get("texts", [])]
    (out / "evidence.json").write_text(json.dumps(rec, indent=2, default=str))
    return rec


async def _snap_into(dev, out: Path, row: dict) -> None:
    try:
        p = out / f"step{row['n']:02d}.png"
        p.write_bytes(await dev.screenshot())
        row["shot"] = str(p)
    except Exception:  # noqa: BLE001
        pass
    try:
        row["texts"] = [e.text or e.desc for e in await dev.ui_elements() if (e.text or e.desc)][:60]
    except Exception:  # noqa: BLE001
        pass


async def _run_all(devs: list, spec: dict, out: Path, condition: str = "") -> list[dict]:
    from .fleet import gather_limited
    sub = out / (condition.replace(" ", "-") if condition else "")

    async def one(d):
        return await capture(d, spec, sub / d.serial.replace(":", "_"), condition)
    rows = await gather_limited((one(d) for d in devs), 25)
    return [r if isinstance(r, dict) else {"serial": "?", "passed": False, "error": str(r), "steps": [],
                                           "crashes": [], "api_errors": [], "condition": condition or "normal"}
            for r in rows]


async def _cond_devs(devs: list, condition: str) -> list:
    ok = []
    for d in devs:
        if d.serial.startswith("ios-"):
            continue
        if d.serial.startswith("web-") and condition not in WEB_CONDITIONS:
            continue
        if await _is_real(d):
            continue  # lasting settings are never changed on real devices
        ok.append(d)
    return ok


async def _suite(tests_dir: Path | None, devs: list, out: Path, exclude: Path) -> dict | None:
    """Every other test, run once per device kind; returns {test file: {serial: passed}}."""
    if not tests_dir or not tests_dir.is_dir():
        return None
    from .agent import test_files
    from .testrunner import run_test
    files = [f for f in test_files(tests_dir) if f.resolve() != exclude.resolve() and "tickets" not in f.parts]
    if not files:
        return None
    table: dict = {}
    for f in files:
        try:
            s = await run_test(f, devs, runs_root=out)
        except Exception as e:  # noqa: BLE001
            table[f.name] = {"_error": str(e)}
            continue
        table[f.name] = {r["serial"]: {"passed": r["passed"], "error": r.get("error")} for r in s["results"]}
    return table


def _tests_dir(t: dict, tests: str = "") -> Path | None:
    if tests:
        p = Path(tests).expanduser()
        p = p if p.is_absolute() or not t.get("project") else Path(t["project"]) / p
        from .policy import _inside, check_project
        base = Path(t["project"]) if t.get("project") else Path.cwd()
        if not _inside(p, base):
            check_project(str(p))   # outside the ticket's project: only where the policy allows
            from .policy import load
            if load()["projects"] is None:
                raise PermissionError(f"tests folder {tests} is outside the project ({base})")
        return p
    if t.get("project") and (Path(t["project"]) / "tests").is_dir():
        return Path(t["project"]) / "tests"
    return None


async def _install(devs: list, apk: str = "", project: str = "", log=lambda m: None) -> str:
    if apk:
        p = Path(apk).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"no build at {apk}")
        targets = [d for d in devs if not d.serial.startswith(("web-", "ios-"))]
        await asyncio.gather(*(d.install(str(p)) for d in targets))
        return f"installed {p.name} on {len(targets)} device(s)"
    if project:
        from .devloop import app_update
        upd = await app_update(project, [d for d in devs if not d.serial.startswith(("web-", "ios-"))], log=log)
        return f"build: {upd['action']} ({upd['seconds']}s)"
    return ""


def _first_fail(rows: list[dict]) -> dict | None:
    return next((r for r in rows if not r["passed"]), None)


def _fmt_row(r: dict) -> str:
    if r["passed"]:
        return f"  ✅ {r['serial']}: all {len(r['steps'])} steps passed ({r['seconds']}s)"
    step = r["steps"][r["failed_step"]]["step"] if r.get("failed_step") is not None and r["steps"] else ""
    where = f" at step {r['failed_step'] + 1} {json.dumps(step)[:70]}" if r.get("failed_step") is not None else ""
    return f"  ❌ {r['serial']}{where}: {(r.get('error') or 'failed')[:200]}"


def _jpeg(path: str | None) -> bytes | None:
    if not path:
        return None
    try:
        from .imaging import to_jpeg
        return to_jpeg(Path(path).read_bytes(), 900, 72)[0]
    except Exception:  # noqa: BLE001
        return None


def _last_shot(r: dict | None) -> str | None:
    if not r:
        return None
    for s in reversed(r.get("steps", [])):
        if s.get("shot"):
            return s["shot"]
    return None


# ======================================================================= look ===
async def look(tid: str, steps, devs: list, app: str | None = None, apk: str = "", build: bool = False,
               hunt: bool = True, suite: bool = True, tests: str = "", clear_data: bool = True) -> tuple[str, bytes | None]:
    """'before': how the app behaves now. steps = how to get there + what should be true."""
    t = get(tid)
    steps = _steps(steps)
    if not steps:
        raise ValueError("give the steps: how to reach the screen and what should be true there, e.g. "
                         "[launch, {tap: Menu}, {tap: Shawarma}, {assert_text: Checkout}]")
    if not devs:
        raise ValueError("no devices to look on")
    test = _write_test(t, steps, app)
    spec = {"name": t["title"], "steps": steps, "app": app, "clear_data": clear_data and bool(app)}
    out = Path(t["folder"]) / "before"
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    lines = [f"🔎 BEFORE — {t['id']} ({t['kind']}): {t['title']}"]
    inst = await _install(devs, apk, t["project"] if build else "")
    if inst:
        lines.append("  " + inst)
    rows = await _run_all(devs, spec, out)
    fails = [r for r in rows if not r["passed"]]
    lines += [_fmt_row(r) for r in rows]
    found_in = []
    if hunt and not fails:
        for cond in CONDITIONS:
            cdevs = await _cond_devs(devs, cond)
            if not cdevs:
                continue
            crow = await _run_all(cdevs, spec, out, cond)
            rows += crow
            bad = [r for r in crow if not r["passed"]]
            if bad:
                found_in.append(cond)
                lines.append(f"  🎯 fails with {cond}:")
                lines += ["  " + _fmt_row(r) for r in bad]
        fails = [r for r in rows if not r["passed"]]
    base = await _suite(_tests_dir(t, tests), devs, out / "suite", test) if suite else None
    reproduced = bool(fails)
    t["before"] = {"at": time.time(), "rows": rows, "suite": base, "reproduced": reproduced,
                   "only_with": found_in, "apk": apk, "test": str(test), "app": app,
                   "devices": [d.serial for d in devs]}
    t["steps"] = steps
    t["app"] = app
    t["status"] = "reproduced" if reproduced and t["kind"] == "bug" else (
        "gap confirmed" if reproduced else "not reproduced")
    t["events"].append({"at": time.time(), "what": f"looked: {t['status']}"})
    save(t)
    lines.append("")
    if t["kind"] == "bug":
        if reproduced:
            lines.append(f"✅ Reproduced on {len({r['serial'] for r in fails})} of {len(devs)} device(s)"
                         + (f", only with {', '.join(found_in)}" if found_in else "")
                         + ". The ticket test fails now, so it will prove the fix.")
        else:
            lines.append("⚠️ Not reproduced: every step passed on every device"
                         + (" and under every condition" if hunt else "") +
                         ". Add the step or assertion that shows the bug (e.g. assert_text the thing that should be "
                         "there), or try other devices, then look again. Until it fails, it can't prove a fix.")
    else:
        if reproduced:
            missing = [_fmt_row(r) for r in fails][:3]
            lines.append("✅ Confirmed what's missing — the ticket test fails now on: ")
            lines += missing
            lines.append("Build it, then ticket_check. The same steps must pass afterwards.")
        else:
            lines.append("⚠️ The ticket's steps already pass, so the app may already do this. Add assertions for "
                         "what's still missing, or close the ticket.")
    if base:
        broken = sum(1 for v in base.values() for r in v.values() if isinstance(r, dict) and not r.get("passed"))
        lines.append(f"📋 Baseline: {len(base)} other test(s) recorded"
                     + (f"; {broken} run(s) already failing before any change (they won't be blamed on the fix)"
                        if broken else ", all passing"))
    for r in rows:
        if r.get("crashes"):
            lines.append("💥 crash log:\n" + r["crashes"][-1][-900:])
            break
    lines.append(f"🧪 ticket test saved: {test}")
    lines.append(f"📁 evidence: {out}")
    first = _first_fail(rows)
    return "\n".join(lines), _jpeg(_last_shot(first or (rows[0] if rows else None)))


# ====================================================================== check ===
def _regions(mask, max_boxes: int = 6) -> list[list[int]]:
    """Boxes around the areas that changed (on a coarse grid, so a moved row is one box, not hundreds)."""
    w, h = mask.size
    cell = max(8, min(w, h) // 40)
    gw, gh = (w + cell - 1) // cell, (h + cell - 1) // cell
    small = mask.resize((gw, gh), resample=2)  # bilinear: any changed pixel in a cell shows up
    px = small.load()
    hot = {(x, y) for y in range(gh) for x in range(gw) if px[x, y] > 8}
    boxes = []
    while hot and len(boxes) < 50:
        stack = [hot.pop()]
        x0 = x1 = stack[0][0]
        y0 = y1 = stack[0][1]
        while stack:
            cx, cy = stack.pop()
            x0, x1, y0, y1 = min(x0, cx), max(x1, cx), min(y0, cy), max(y1, cy)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nb = (cx + dx, cy + dy)
                    if nb in hot:
                        hot.discard(nb)
                        stack.append(nb)
        boxes.append([x0 * cell, y0 * cell, min(w, (x1 + 1) * cell), min(h, (y1 + 1) * cell)])
    boxes.sort(key=lambda b: -(b[2] - b[0]) * (b[3] - b[1]))
    return boxes[:max_boxes]


def _pixel_diff(a: str | None, b: str | None, out: Path) -> tuple[float, list] | None:
    """Side-by-side before | after | changes (red, boxed); returns (% of pixels changed, boxes)."""
    if not a or not b or not Path(a).exists() or not Path(b).exists():
        return None
    from PIL import Image, ImageChops, ImageDraw
    ia, ib = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
    if ia.size != ib.size:
        ib = ib.resize(ia.size)
    diff = ImageChops.difference(ia, ib).convert("L").point(lambda v: 255 if v > 24 else 0)
    hist = diff.histogram()
    changed = 100.0 * hist[255] / (ia.size[0] * ia.size[1])
    boxes = _regions(diff) if changed > 0 else []
    w, h = ia.size
    scale = min(1.0, 520 / h)
    sw, sh = int(w * scale), int(h * scale)
    canvas = Image.new("RGB", (sw * 3 + 40, sh + 36), (255, 255, 255))
    overlay = ib.copy()
    red = Image.new("RGB", ib.size, (230, 40, 60))
    overlay.paste(red, mask=diff)
    d = ImageDraw.Draw(canvas)
    for i, im in enumerate((ia, ib, Image.blend(ib, overlay, 0.75))):
        ox = 10 + i * (sw + 10)
        canvas.paste(im.resize((sw, sh)), (ox, 30))
        if i:  # mark the changed areas on AFTER and CHANGED
            for k, (x0, y0, x1, y1) in enumerate(boxes):
                rect = [ox + x0 * scale - 2, 30 + y0 * scale - 2, ox + x1 * scale + 2, 30 + y1 * scale + 2]
                d.rectangle(rect, outline=(230, 40, 60), width=2)
                d.text((rect[0] + 3, rect[1] + 2), str(k + 1), fill=(230, 40, 60))
    for i, label in enumerate(("BEFORE", "AFTER", f"CHANGED {changed:.1f}%")):
        d.text((10 + i * (sw + 10), 8), label, fill=(30, 30, 40))
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return round(changed, 2), boxes


def _confidence(c: dict) -> int:
    score = 0
    if c["proven"]:
        score += 40
    elif c["ticket_passes"]:
        score += 15
    if c["ticket_passes"]:
        score += 20
    if not c["regressions"]:
        score += 20
    if c["sweep_total"]:
        score += round(10 * (c["sweep_total"] - len(c["sweep_fails"])) / c["sweep_total"])
    else:
        score += 5
    if not c["new_crashes"] and not c["new_api_errors"]:
        score += 10
    if c["slower"]:
        score -= 5
    if c["suite_missing"]:
        score -= 5
    return max(0, min(100, score))


async def check(tid: str, devs: list, apk: str = "", build: bool = False, suite: bool = True, sweep: bool = True,
                tests: str = "", label: str = "", count: bool = True, max_attempts: int | None = None,
                repeat: int = 1, log=lambda m: None) -> tuple[str, bytes | None, dict]:
    """'after': install the new build, prove the ticket, catch regressions, compare with before."""
    t = get(tid)
    if "before" not in t:
        tf = ticket_test(t)
        if not tf.exists():
            raise ValueError(f"look at {t['id']} first (ticket_look) so there's a 'before' to compare with")
        import yaml
        spec0 = yaml.safe_load(tf.read_text())
        t["steps"], t["app"] = spec0.get("steps", []), spec0.get("app")
        t["before"] = {"rows": [], "suite": None, "reproduced": False, "test": str(tf), "missing": True}
    if not devs:
        raise ValueError("no devices to check on")
    max_attempts = max_attempts or MAX_ATTEMPTS
    before = t["before"]
    spec = {"name": t["title"], "steps": t["steps"], "app": t.get("app"), "clear_data": bool(t.get("app"))}
    n = t["attempts"] + (1 if count else 0)
    tag = label or f"attempt{n}"
    out = Path(t["folder"]) / tag
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    t0 = time.monotonic()
    inst = await _install(devs, apk, t["project"] if build else "", log)
    rows = await _run_all(devs, spec, out / "after")
    flaky_runs = []
    for i in range(2, max(1, repeat) + 1):  # flake guard: a lucky pass doesn't count
        again = await _run_all(devs, spec, out / f"repeat{i}")
        flaky_runs += [r for r in again if not r["passed"]]
    ticket_passes = all(r["passed"] for r in rows) and bool(rows) and not flaky_runs

    # same conditions as before, plus every other condition (blast radius)
    sweep_rows, sweep_fails, sweep_total = [], [], 0
    if sweep:
        for cond in CONDITIONS:
            cdevs = await _cond_devs(devs, cond)
            if not cdevs:
                continue
            crow = await _run_all(cdevs, spec, out / "after", cond)
            sweep_rows += crow
            sweep_total += len(crow)
            sweep_fails += [r for r in crow if not r["passed"]]

    # regressions: other tests that passed before and fail now
    tdir = _tests_dir(t, tests)
    after_suite = await _suite(tdir, devs, out / "suite", Path(before["test"])) if suite else None
    regressions, newly_fixed, still_broken, suite_missing = [], [], [], False
    base = before.get("suite")
    if suite and tdir and after_suite is not None and base is None:
        suite_missing = True  # no baseline: a failure can't be told apart from an old one
    for test, per in (after_suite or {}).items():
        for serial, r in per.items():
            if not isinstance(r, dict):
                continue
            was = ((base or {}).get(test) or {}).get(serial)
            if not r["passed"] and (was is None or was.get("passed")):
                regressions.append({"test": test, "serial": serial, "error": r.get("error"),
                                    "new_test": was is None})
            elif not r["passed"]:
                still_broken.append({"test": test, "serial": serial})
            elif was is not None and not was.get("passed"):
                newly_fixed.append({"test": test, "serial": serial})

    # compare with before: screenshots, crashes, API errors, speed
    b_rows = {r["serial"]: r for r in before["rows"] if r.get("condition", "normal") == "normal"}
    visuals, new_crashes, new_api, slower, analytics = [], [], [], [], []
    for r in rows:
        b = b_rows.get(r["serial"])
        if not b:
            continue
        for s in r["steps"]:
            bs = next((x for x in b["steps"] if x["n"] == s["n"]), None)
            pd = _pixel_diff(bs and bs.get("shot"), s.get("shot"),
                             out / "compare" / f"{r['serial'].replace(':', '_')}_step{s['n']:02d}.png")
            if pd is not None:
                pct, boxes = pd
                added = [x for x in s.get("texts", []) if x not in (bs or {}).get("texts", [])]
                gone = [x for x in (bs or {}).get("texts", []) if x not in s.get("texts", [])]
                visuals.append({"serial": r["serial"], "n": s["n"], "step": s["step"], "changed": pct, "regions": boxes,
                                "image": str(out / "compare" / f"{r['serial'].replace(':', '_')}_step{s['n']:02d}.png"),
                                "added": added[:8], "gone": gone[:8]})
        if r.get("crashes") and not b.get("crashes"):
            new_crashes.append(r["serial"])
        extra = [e for e in r.get("api_errors", []) if e.split(" ")[0:3] not in [x.split(" ")[0:3] for x in b.get("api_errors", [])]]
        if extra:
            new_api.append({"serial": r["serial"], "errors": extra[:5]})
        from . import posthog
        ad = posthog.diff(b.get("analytics") or [], r.get("analytics") or [])
        if any(ad.values()):
            analytics.append({"serial": r["serial"], **ad})
        if b.get("passed") and r["passed"] and b["seconds"] > 0.5 and r["seconds"] > b["seconds"] * 1.5:
            slower.append({"serial": r["serial"], "before": b["seconds"], "after": r["seconds"]})

    proven = bool(before.get("reproduced")) and ticket_passes
    c = {"ticket_passes": ticket_passes, "proven": proven, "repeat": max(1, repeat),
         "flaky_runs": [{"serial": r["serial"], "error": r.get("error")} for r in flaky_runs], "regressions": regressions, "newly_fixed": newly_fixed,
         "still_broken": still_broken, "sweep_total": sweep_total, "sweep_fails": sweep_fails,
         "new_crashes": new_crashes, "new_api_errors": new_api, "slower": slower, "suite_missing": suite_missing,
         "analytics": analytics}
    passed = ticket_passes and not regressions and not sweep_fails and not new_crashes
    c["confidence"] = _confidence(c)
    c["verdict"] = "PASS" if passed else "FAIL"
    result = {"ticket": t["id"], "label": tag, "at": time.time(), "seconds": round(time.monotonic() - t0, 1),
              "install": inst, "apk": apk, "rows": rows, "sweep_rows": sweep_rows, "suite": after_suite,
              "visuals": visuals, **c}
    from . import review
    if review.enabled():  # the independent Claude reviewer (opt-in, outbound); can only lower the result
        log("visual review by Claude")
        await asyncio.to_thread(review.claude_review, t, result, log)  # a slow API must not stall the event loop
        passed, c["confidence"], c["verdict"] = result["verdict"] == "PASS", result["confidence"], result["verdict"]
    try:
        from .history import commit_of
        result["commit"] = commit_of(Path(t["project"])) if t.get("project") else {}
    except Exception:  # noqa: BLE001
        result["commit"] = {}
    (out / "result.json").write_text(json.dumps(result, indent=2, default=str))
    _junit(t, result, out / "junit.xml")
    md = pr_comment(t, result)
    (out / "pr.md").write_text(md)
    report = build_report(t, result, out / "report.html")
    from .dlp import redact_file  # these get pasted into PRs and shared: no secrets in them
    result["redacted"] = sum(redact_file(f) for f in (out / "pr.md", out / "junit.xml", report))
    result["report"], result["junit"], result["pr"] = str(report), str(out / "junit.xml"), str(out / "pr.md")

    if count:
        t["attempts"] = n
    t.setdefault("checks", []).append({k: result[k] for k in ("label", "at", "verdict", "confidence", "apk",
                                                              "report", "junit", "pr")})
    if passed:
        t["status"] = "verified"
    elif count and t["attempts"] >= max_attempts:
        t["status"] = "needs a human"
    else:
        t["status"] = "fix failed"
    t["events"].append({"at": time.time(), "what": f"{tag}: {c['verdict']} ({c['confidence']}%)"})
    save(t)
    text = format_check(t, result, max_attempts)
    first = _first_fail(rows) or (sweep_fails[0] if sweep_fails else None)
    shot = None
    if first:
        shot = _jpeg(_last_shot(first))
    elif visuals:
        shot = _jpeg(max(visuals, key=lambda v: v["changed"])["image"])
    return text, shot, result


def latest_check(tid: str) -> tuple[dict, dict, Path]:
    t = get(tid)
    if not t.get("checks"):
        raise ValueError(f"{t['id']} has no check yet: run ticket_check first")
    report = Path(t["checks"][-1]["report"])
    folder_ = folder(t["id"]).resolve()
    if folder_ not in report.resolve().parents:
        raise ValueError("the check's files aren't inside the ticket's folder")
    return t, json.loads((report.parent / "result.json").read_text()), report.parent


def visual_review(tid: str, reviews: list[dict] | None, by: str = "agent") -> tuple[str, list[bytes]]:
    """No reviews: the screens to review (text + images). With reviews: record them (they can only
    lower the result) and rewrite the report, PR description and ticket status."""
    from . import review
    t, r, out = latest_check(tid)
    if not reviews:
        cands = review.candidates(r)
        if not cands:
            return (f"{t['id']}: no screen changed by {review.MIN_CHANGED}% or more since 'before'; nothing to review", [])
        text = [f"{t['id']}: {t['title']}",
                "Each image is BEFORE | AFTER | CHANGED (red) with the changed areas boxed. For each id, is the",
                "change what the ticket asks for? Answer with ticket_visual_review(reviews=[{id, verdict:",
                "intended|regression|unclear, note}]). A regression fails the check; nothing here can pass it.", ""]
        text += [review.describe(v) for v in cands]
        return "\n".join(text), [j for j in (review.jpeg(v.get("image"), 1200) for v in cands) if j]
    summary = review.apply(r, reviews, by)
    if not summary["recorded"]:
        return ("no review recorded: use the ids shown by ticket_visual_review and verdicts "
                "intended, regression or unclear", [])
    (out / "result.json").write_text(json.dumps(r, indent=2, default=str))
    (out / "pr.md").write_text(pr_comment(t, r))
    build_report(t, r, out / "report.html")
    from .dlp import redact_file
    for f in (out / "pr.md", out / "report.html"):
        redact_file(f)
    t["checks"][-1].update(verdict=r["verdict"], confidence=r["confidence"])
    if r["verdict"] == "FAIL" and t.get("status") == "verified":
        t["status"] = "fix failed"
    t["events"].append({"at": time.time(), "what": f"visual review by {by}: {summary['regressions']} regression(s), "
                                                  f"{summary['unclear']} unclear → {r['verdict']} ({r['confidence']}%)"})
    save(t)
    return (f"recorded {summary['recorded']} review(s): {summary['regressions']} regression(s), {summary['unclear']} unclear "
            f"→ {r['verdict']} ({r['confidence']}%). Report and PR description updated.", [])


def format_check(t: dict, r: dict, max_attempts: int = MAX_ATTEMPTS) -> str:
    icon = "✅" if r["verdict"] == "PASS" else "❌"
    lines = [f"{icon} {r['verdict']} — {t['id']}: {t['title']}  (confidence {r['confidence']}%, {r['label']}, {r['seconds']}s)"]
    if r.get("install"):
        lines.append("  " + r["install"])
    if t["before"].get("missing"):
        lines.append("  ⚠️ no 'before' on this machine, so nothing to compare with: this only shows the fix passes")
    if r["proven"]:
        lines.append("  🔴→🟢 proven: the ticket test failed before this change and passes now")
    elif r["ticket_passes"]:
        lines.append("  ⚠️ passes, but the ticket test also passed BEFORE, so this doesn't prove the fix — "
                     "add an assertion that fails without the fix")
    elif r.get("flaky_runs"):
        lines.append(f"  🎲 FLAKY: passed once but failed {len(r['flaky_runs'])} of {r['repeat'] - 1} repeat run(s) — "
                     + "; ".join(f"{x['serial']}: {(x['error'] or '')[:80]}" for x in r["flaky_runs"][:3]))
    else:
        lines.append("  ticket test still fails:")
        lines += ["  " + _fmt_row(x) for x in r["rows"] if not x["passed"]][:6]
    if r.get("repeat", 1) > 1 and not r.get("flaky_runs") and r["ticket_passes"]:
        lines.append(f"  🎲 stable: passed {r['repeat']} times in a row on every device")
    if r["sweep_total"]:
        if r["sweep_fails"]:
            lines.append(f"  🌪 fails under {len(r['sweep_fails'])}/{r['sweep_total']} conditions:")
            lines += [f"    {x['condition']}: " + _fmt_row(x).strip() for x in r["sweep_fails"]][:6]
        else:
            lines.append(f"  🌪 also passes under {', '.join(CONDITIONS)} ({r['sweep_total']} runs)")
    if r["regressions"]:
        lines.append(f"  🚨 {len(r['regressions'])} regression(s) — passed before, fail now:")
        lines += [f"    {x['test']} on {x['serial']}: {(x['error'] or '')[:140]}" for x in r["regressions"][:8]]
    elif r.get("suite"):
        lines.append(f"  📋 no regressions in {len(r['suite'])} other test(s)")
    if r.get("suite_missing"):
        lines.append("  ⚠️ no baseline suite from 'before' — run ticket_look with suite on for exact regression tracking")
    if r["newly_fixed"]:
        lines.append(f"  🎁 bonus: {len(r['newly_fixed'])} test run(s) that were already failing now pass")
    if r["still_broken"]:
        lines.append(f"  · {len(r['still_broken'])} run(s) were already failing before and still fail (not blamed)")
    if r["new_crashes"]:
        lines.append(f"  💥 new crash on {', '.join(r['new_crashes'])}")
    for a in r["new_api_errors"]:
        lines.append(f"  🌐 new API errors on {a['serial']}: {'; '.join(a['errors'][:3])}")
    for s in r["slower"]:
        lines.append(f"  🐢 slower on {s['serial']}: {s['before']}s → {s['after']}s")
    for a in r.get("analytics") or []:
        bits = ([f"new: {', '.join(a['new'][:5])}"] if a["new"] else []) + (
            [f"no longer sent: {', '.join(a['gone'][:5])}"] if a["gone"] else []) + (
            [f"count changed: {', '.join(a['changed'][:5])}"] if a["changed"] else [])
        lines.append(f"  📊 analytics on {a['serial']}: {'; '.join(bits)}")
    for i in (r.get("visual_review") or {}).get("items", []):
        icon = {"regression": "❌", "unclear": "❔", "intended": "✓"}[i["verdict"]]
        lines.append(f"  {icon} visual review {i['id']}: {i['verdict']}" + (f" — {i['note']}" if i["note"] else ""))
    changed = [v for v in r["visuals"] if v["changed"] >= 0.5]
    if changed and not r.get("visual_review"):
        lines.append("  👀 ticket_visual_review shows the screens that changed most; say which are intended")
    if changed:
        lines.append(f"  🖼 {len(changed)} screen(s) look different from before:")
        for v in sorted(changed, key=lambda v: -v["changed"])[:5]:
            bits = ([f"+{', '.join(map(repr, v['added'][:3]))}"] if v["added"] else []) + (
                [f"-{', '.join(map(repr, v['gone'][:3]))}"] if v["gone"] else [])
            lines.append(f"    step {v['n'] + 1} on {v['serial']}: {v['changed']}% changed {' '.join(bits)}")
    status = t["status"]
    if status == "needs a human":
        lines.append(f"  🙋 {t['attempts']} attempts failed (limit {max_attempts}). Stop and hand this to a person "
                     "with the report.")
    elif r["verdict"] == "FAIL":
        lines.append(f"  ↩️ attempt {t['attempts']} of {max_attempts}: fix what's listed, then ticket_check again")
    else:
        lines.append("  Next: open the PR with pr.md as the description (ticket_close records the fix for next time)")
    lines.append(f"  report: {r['report']}\n  PR comment: {r['pr']}\n  JUnit: {r['junit']}")
    return "\n".join(lines)


# ================================================================ outputs ===
def _junit(t: dict, r: dict, path: Path) -> None:
    from xml.sax.saxutils import escape, quoteattr
    cases = []
    for x in r["rows"]:
        cases.append(("ticket", x["serial"], x))
    for x in r["sweep_rows"]:
        cases.append((f"ticket ({x['condition']})", x["serial"], x))
    fails = sum(not c[2]["passed"] for c in cases) + len(r["regressions"])
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<testsuites name={quoteattr("InfiniteBuild " + t["id"])} tests="{len(cases) + len(r["regressions"])}" '
           f'failures="{fails}" time="{r["seconds"]}">',
           f'<testsuite name={quoteattr(t["id"] + ": " + t["title"])} tests="{len(cases)}" '
           f'failures="{sum(not c[2]["passed"] for c in cases)}">']
    for name, serial, x in cases:
        out.append(f'<testcase classname={quoteattr(name)} name={quoteattr(serial)} time="{x.get("seconds", 0)}">')
        if not x["passed"]:
            out.append(f'<failure message={quoteattr(x.get("error") or "failed")}>'
                       f'{escape(_fmt_row(x))}</failure>')
        out.append("</testcase>")
    out.append("</testsuite>")
    if r["regressions"]:
        out.append(f'<testsuite name="regressions" tests="{len(r["regressions"])}" failures="{len(r["regressions"])}">')
        for g in r["regressions"]:
            out.append(f'<testcase classname={quoteattr(g["test"])} name={quoteattr(g["serial"])}>'
                       f'<failure message="passed before, fails now">{escape(str(g["error"]))}</failure></testcase>')
        out.append("</testsuite>")
    out.append("</testsuites>")
    path.write_text("\n".join(out))


def pr_comment(t: dict, r: dict) -> str:
    icon = "✅" if r["verdict"] == "PASS" else "❌"
    devs = sorted({x["serial"] for x in r["rows"]})
    md = [f"## {icon} InfiniteBuild: {r['verdict']} for {t['id']} — {t['title']}",
          f"**Confidence {r['confidence']}%** · {len(devs)} device(s) · {r['seconds']}s"
          + (f" · `{r['commit'].get('commit', '')}`" if r.get("commit", {}).get("commit") else ""), ""]
    if t.get("source"):
        md.append(f"Ticket: {t['source']}")
    md += ["", "| Check | Result |", "|---|---|",
           f"| Ticket test failed before the change | {'yes' if t['before'].get('reproduced') else 'no ⚠️'} |",
           f"| Ticket test passes now | {'yes' if r['ticket_passes'] else 'no ❌'} |",
           f"| Under {', '.join(CONDITIONS)} | " + (
               f"{r['sweep_total'] - len(r['sweep_fails'])}/{r['sweep_total']} passed" if r["sweep_total"] else "skipped") + " |",
           f"| Regressions in other tests | {len(r['regressions']) or 'none'} |",
           f"| New crashes | {', '.join(r['new_crashes']) or 'none'} |",
           f"| New API errors | {sum(len(a['errors']) for a in r['new_api_errors']) or 'none'} |"]
    if r.get("analytics"):
        md += ["", "**Analytics events (PostHog) that changed**"] + [
            f"- {a['serial']}: " + "; ".join(
                ([f"new `{', '.join(a['new'][:5])}`"] if a["new"] else [])
                + ([f"no longer sent `{', '.join(a['gone'][:5])}`"] if a["gone"] else [])
                + ([f"count changed {', '.join(a['changed'][:5])}"] if a["changed"] else []))
            for a in r["analytics"][:8]]
    if t.get("criteria"):
        md += ["", "**Done when**"] + [f"- [{'x' if r['ticket_passes'] else ' '}] {c}" for c in t["criteria"]]
    if r["regressions"]:
        md += ["", "**Regressions**"] + [f"- `{g['test']}` on {g['serial']}: {g['error']}" for g in r["regressions"][:10]]
    changed = [v for v in r["visuals"] if v["changed"] >= 0.5]
    if changed:
        md += ["", "**Screens that changed**"] + [
            f"- step {v['n'] + 1} on {v['serial']}: {v['changed']}% changed"
            + (f", added {', '.join(map(repr, v['added'][:3]))}" if v["added"] else "")
            + (f", removed {', '.join(map(repr, v['gone'][:3]))}" if v["gone"] else "") for v in changed[:8]]
    vr = r.get("visual_review") or {}
    if vr.get("items"):
        md += ["", f"**Visual review** ({', '.join(vr.get('by', []))})"] + [
            f"- {'❌' if i['verdict'] == 'regression' else '❔' if i['verdict'] == 'unclear' else '✓'} "
            f"`{i['id']}` {i['verdict']}" + (f": {i['note']}" if i["note"] else "") for i in vr["items"]]
    md += ["", f"Before/after screenshots for every step are in the InfiniteBuild report (`report.html`)."]
    return "\n".join(md) + "\n"


def _img_tag(path: str | None, w: int = 220) -> str:
    if not path or not Path(path).exists():
        return '<div class="noimg">no screenshot</div>'
    import base64
    from PIL import Image
    import io
    im = Image.open(path).convert("RGB")
    im.thumbnail((w * 2, w * 4))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=70)
    return f'<img src="data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode()}" width="{w}">'


def build_report(t: dict, r: dict, path: Path) -> Path:
    e = html.escape
    ok = r["verdict"] == "PASS"
    before = {x["serial"]: x for x in t["before"]["rows"] if x.get("condition", "normal") == "normal"}
    parts = [f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(t['id'])} — InfiniteBuild</title>
<style>body{{font:14px/1.5 -apple-system,Segoe UI,Inter,sans-serif;margin:0;background:#f6f7f9;color:#1d1f24}}
header{{background:#fff;border-bottom:1px solid #e3e5ea;padding:20px 28px}}h1{{margin:0 0 4px;font-size:20px}}
.v{{display:inline-block;padding:3px 10px;border-radius:6px;font-weight:600;color:#fff;background:{'#1a7f4b' if ok else '#c4302b'}}}
main{{padding:20px 28px;max-width:1300px}}.card{{background:#fff;border:1px solid #e3e5ea;border-radius:8px;padding:16px 18px;margin:0 0 16px}}
table{{border-collapse:collapse;width:100%}}td,th{{text-align:left;padding:6px 8px;border-bottom:1px solid #eef0f3;vertical-align:top}}
.row{{display:flex;gap:14px;align-items:flex-start;flex-wrap:wrap}}.step{{font:12px ui-monospace,Menlo,monospace;color:#555}}
.bad{{color:#c4302b}}.good{{color:#1a7f4b}}.noimg{{width:220px;height:120px;background:#eef0f3;display:flex;align-items:center;justify-content:center;color:#888;border-radius:6px}}
img{{border-radius:6px;border:1px solid #e3e5ea}}.lbl{{font-size:11px;font-weight:600;color:#888;letter-spacing:.04em}}</style></head><body>
<header><span class="v">{r['verdict']}</span> <b>confidence {r['confidence']}%</b>
<h1>{e(t['id'])}: {e(t['title'])}</h1><div>{e(t['kind'])} · {e(r['label'])} · {r['seconds']}s
{(' · ' + e(t['source'])) if t.get('source') else ''}</div></header><main>"""]
    checks = [("Ticket test failed before the change (proves the test catches it)", t["before"].get("reproduced")),
              ("Ticket test passes on every device now", r["ticket_passes"]),
              ("Passes under " + ", ".join(CONDITIONS), not r["sweep_fails"] if r["sweep_total"] else None),
              ("No regressions in other tests", not r["regressions"] if r.get("suite") else None),
              ("No new crashes", not r["new_crashes"]), ("No new API errors", not r["new_api_errors"])]
    parts.append('<div class="card"><table>' + "".join(
        f"<tr><td>{e(k)}</td><td class=\"{'good' if v else 'bad' if v is False else ''}\">"
        f"{'yes' if v else 'NO' if v is False else 'not run'}</td></tr>" for k, v in checks) + "</table></div>")
    if t.get("criteria"):
        parts.append('<div class="card"><b>Done when</b><ul>' + "".join(f"<li>{e(c)}</li>" for c in t["criteria"]) + "</ul></div>")
    if r["regressions"]:
        parts.append('<div class="card"><b class="bad">Regressions</b><table>' + "".join(
            f"<tr><td>{e(g['test'])}</td><td>{e(g['serial'])}</td><td>{e(str(g['error']))}</td></tr>"
            for g in r["regressions"]) + "</table></div>")
    vr = r.get("visual_review") or {}
    if vr.get("items"):
        cls = {"regression": "bad", "intended": "good", "unclear": ""}
        parts.append(f'<div class="card"><b>Visual review</b> <span class="step">by {e(", ".join(vr.get("by", [])))}</span>'
                     + "".join(f'<div class="step" style="margin-top:12px"><span class="{cls[i["verdict"]]}">'
                               f'{e(i["verdict"].upper())}</span> {e(i["id"])}: {e(i["note"])}</div>'
                               f'<div>{_img_tag(i.get("image"), 660)}</div>' for i in vr["items"]) + "</div>")
    for x in r["rows"]:
        b = before.get(x["serial"], {"steps": []})
        parts.append(f'<div class="card"><b>{e(x["serial"])}</b> — before: '
                     f'<span class="{"good" if b.get("passed") else "bad"}">{"passed" if b.get("passed") else e(b.get("error") or "failed")}</span>'
                     f' · after: <span class="{"good" if x["passed"] else "bad"}">{"passed" if x["passed"] else e(x.get("error") or "failed")}</span>')
        for s in x["steps"]:
            bs = next((y for y in b["steps"] if y["n"] == s["n"]), {})
            v = next((v for v in r["visuals"] if v["serial"] == x["serial"] and v["n"] == s["n"]), None)
            note = f" · {v['changed']}% changed" if v else ""
            parts.append(f'<div class="step">step {s["n"] + 1}: {e(json.dumps(s["step"]))}{note}</div><div class="row">'
                         f'<div><div class="lbl">BEFORE</div>{_img_tag(bs.get("shot"))}</div>'
                         f'<div><div class="lbl">AFTER</div>{_img_tag(s.get("shot"))}</div></div>')
        parts.append("</div>")
    if r.get("analytics"):
        parts.append('<div class="card"><b>Analytics events (PostHog)</b><table>' + "".join(
            f"<tr><td>{e(a['serial'])}</td><td>"
            + (f"<span class=\"good\">new:</span> {e(', '.join(a['new']))}<br>" if a["new"] else "")
            + (f"<span class=\"bad\">no longer sent:</span> {e(', '.join(a['gone']))}<br>" if a["gone"] else "")
            + (f"count changed: {e(', '.join(a['changed']))}" if a["changed"] else "") + "</td></tr>"
            for a in r["analytics"]) + "</table></div>")
    if r["sweep_rows"]:
        parts.append('<div class="card"><b>Conditions</b><table>' + "".join(
            f"<tr><td>{e(x['condition'])}</td><td>{e(x['serial'])}</td><td class=\"{'good' if x['passed'] else 'bad'}\">"
            f"{'passed' if x['passed'] else e(x.get('error') or 'failed')}</td></tr>" for x in r["sweep_rows"]) + "</table></div>")
    parts.append("</main></body></html>")
    path.write_text("".join(parts))
    return path


# ===================================================================== shrink ===
async def shrink(tid: str, devs: list, max_runs: int = 40) -> tuple[str, list]:
    """Cut the ticket's failing steps down to the fewest that still fail the same way: the agent sees
    exactly what triggers the bug, and the ticket test gets shorter and faster."""
    t = get(tid)
    steps = list(t.get("steps") or [])
    if not steps:
        raise ValueError("look at the ticket first")
    devs = devs[:1]
    spec0 = {"name": t["title"], "app": t.get("app"), "clear_data": bool(t.get("app"))}
    runs = 0

    def kind(err: str | None) -> str:
        err = err or ""
        m = re.search(r"((?:[\w$]+\.)+[\w$]*(?:Exception|Error))", err)
        return m.group(1) if "CRASHED" in err and m else err.split(":")[0]

    async def fails(st: list) -> str | None:
        nonlocal runs
        runs += 1
        rows = await _run_all(devs, {**spec0, "steps": st}, Path(t["folder"]) / "shrink" / f"try{runs:02d}")
        bad = _first_fail(rows)
        return kind(bad["error"]) if bad else None

    want = await fails(steps)
    if not want:
        return "the ticket's steps don't fail on this device, so there's nothing to shrink", steps
    def is_launch(x) -> bool:
        return x == "launch" or (isinstance(x, dict) and "launch" in x)

    # delta debugging: try dropping chunks, big ones first, then smaller
    size = max(1, len(steps) // 2)
    while size >= 1 and runs < max_runs:
        i, cut = 0, False
        while i + size <= len(steps) and runs < max_runs:
            chunk = steps[i:i + size]
            trial = steps[:i] + steps[i + size:]
            if trial and not any(is_launch(x) for x in chunk) and await fails(trial) == want:
                steps, cut = trial, True   # not needed to make it fail
            else:
                i += 1
        if not cut:
            size //= 2
        else:
            size = min(size, max(1, len(steps) // 2))
    removed = len(t["steps"]) - len(steps)
    if removed:
        t["steps_full"] = t.get("steps_full") or t["steps"]
        t["steps"] = steps
        _write_test(t, steps, t.get("app"))
        t["events"].append({"at": time.time(), "what": f"shrunk {removed} step(s)"})
        save(t)
    lines = [f"✂️ {len(steps)} step(s) still fail the same way ({want}); removed {removed} in {runs} runs:"]
    lines += [f"  {i + 1}. {json.dumps(s)}" for i, s in enumerate(steps)]
    return "\n".join(lines), steps


# ======================================================================= race ===
async def race(tid: str, apks: list[str], devs: list, suite: bool = True, sweep: bool = True) -> tuple[str, dict]:
    """Check several candidate builds at once, each on its own devices, and rank them."""
    apks = [a for a in apks if a]
    if len(apks) < 2:
        raise ValueError("race needs two or more builds")
    if len(devs) < len(apks):
        raise ValueError(f"{len(apks)} builds need at least {len(apks)} devices (have {len(devs)})")
    groups = [devs[i::len(apks)] for i in range(len(apks))]
    t = get(tid)
    results = await asyncio.gather(*(check(tid, g, apk=a, suite=suite, sweep=sweep, label=f"race-{i + 1}",
                                           count=False) for i, (a, g) in enumerate(zip(apks, groups))),
                                   return_exceptions=True)
    ranked = []
    for a, g, res in zip(apks, groups, results):
        if isinstance(res, BaseException):
            ranked.append({"apk": a, "verdict": "ERROR", "confidence": 0, "error": str(res), "devices": [d.serial for d in g]})
        else:
            ranked.append({"apk": a, "verdict": res[2]["verdict"], "confidence": res[2]["confidence"],
                           "report": res[2]["report"], "devices": [d.serial for d in g],
                           "regressions": len(res[2]["regressions"]), "sweep_fails": len(res[2]["sweep_fails"])})
    ranked.sort(key=lambda x: (x["verdict"] != "PASS", -x["confidence"], x.get("regressions", 0)))
    t = get(tid)
    t["attempts"] += 1
    t["race"] = ranked
    best = ranked[0]
    t["status"] = "verified" if best["verdict"] == "PASS" else ("needs a human" if t["attempts"] >= MAX_ATTEMPTS else "fix failed")
    t["events"].append({"at": time.time(), "what": f"race of {len(apks)}: best {Path(best['apk']).name} {best['verdict']}"})
    save(t)
    lines = [f"🏁 {len(apks)} builds checked in parallel for {t['id']}:"]
    for i, x in enumerate(ranked, 1):
        lines.append(f"  {i}. {'✅' if x['verdict'] == 'PASS' else '❌'} {Path(x['apk']).name}: {x['verdict']} "
                     f"{x['confidence']}% on {', '.join(x['devices'])}"
                     + (f" · {x['regressions']} regression(s)" if x.get("regressions") else "")
                     + (f" · fails {x['sweep_fails']} condition(s)" if x.get("sweep_fails") else "")
                     + (f" · {x['error']}" if x.get("error") else ""))
    lines.append(f"Winner: {Path(best['apk']).name}" + (f" — report {best['report']}" if best.get("report") else ""))
    return "\n".join(lines), {"ranked": ranked}


# ====================================================================== close ===
def close(tid: str, notes: str = "", files: list[str] | None = None) -> dict:
    """Record how it was fixed; similar future tickets get this as a hint."""
    t = get(tid)
    if not files and t.get("project"):
        try:
            r = subprocess.run(["git", "diff", "--name-only", "HEAD~1"], cwd=t["project"], capture_output=True,
                               text=True, timeout=10)
            files = [f for f in r.stdout.split() if f][:20]
        except (OSError, subprocess.TimeoutExpired):
            files = []
    t["fix"] = {"notes": notes, "files": files or [], "at": time.time(),
                "verified": t["status"] == "verified"}
    t["status"] = "closed" + ("" if t["status"] == "verified" else f" (was {t['status']})")
    t["events"].append({"at": time.time(), "what": "closed"})
    return save(t)


def status_text(tid: str = "") -> str:
    if tid:
        t = get(tid)
        lines = [describe(t)]
        for c in t.get("checks", [])[-5:]:
            lines.append(f"   {c['label']}: {c['verdict']} {c['confidence']}% — {c['report']}")
        lines.append(f"   ticket test: {ticket_test(t)}")
        return "\n".join(lines)
    rows = all_tickets()
    if not rows:
        return "no tickets yet (ticket_open)"
    return "\n".join(f"{r['id']}  {r['status']:<15} {r['kind']:<8} {r['title'][:70]}" for r in rows[:40])
