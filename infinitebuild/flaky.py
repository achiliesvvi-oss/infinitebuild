"""Flaky tests: how often each one flakes, quarantine, and bisecting the commit that broke one.

* stats():      per test, from the history every suite run records (history.py): runs, failures,
                flaky passes (failed, then passed on retry), flake rate, and the current clean streak.
* quarantine:   a quarantined test still runs and is reported, but its failures don't fail the suite,
                CI or a ticket check. Kept in <tests>/.infinitebuild-quarantine.json (commit it, so
                everyone's CI agrees). `auto()` quarantines tests whose flake rate is too high and
                releases them after a clean streak.
                Only a person can quarantine a test that simply fails; an agent can quarantine only a
                test with recorded flakiness, so quarantine can't hide a real regression.
* bisect():     checks out commits between the last good and the first bad one in a temporary git
                worktree, rebuilds the app, runs the test `repeats` times on each, and binary-searches
                to the commit that broke it (or made it flaky: any failure counts as bad).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import history

AUTO_RATE = 0.2      # flaky in 20% or more of recent runs ...
AUTO_MIN_RUNS = 5    # ... with at least this many runs
RELEASE_STREAK = 10  # clean passes in a row to leave quarantine automatically
WINDOW = 30          # recent runs per test that count
SHA = re.compile(r"^[0-9a-f]{7,40}$")


def _key(test: str) -> str:
    name = Path(str(test)).name
    return name if name.endswith((".yaml", ".yml")) else f"{name}.yaml"


def stats(tests_dir: Path, window: int = WINDOW) -> dict[str, dict]:
    by: dict[str, list] = {}
    for row in history.load(tests_dir):
        by.setdefault(_key(row["test"]), []).append(row)
    out = {}
    for test, rows in by.items():
        recent = rows[-window:]
        flaky = sum(1 for r in recent if r.get("flaky"))
        fails = sum(1 for r in recent if not r["passed"])
        streak = 0
        for r in reversed(rows):
            if r["passed"] and not r.get("flaky"):
                streak += 1
            else:
                break
        out[test] = {"runs": len(recent), "fails": fails, "flaky": flaky,
                     "flake_rate": round(flaky / len(recent), 2) if recent else 0.0,
                     "clean_streak": streak, "last": recent[-1]["time"] if recent else 0}
    return dict(sorted(out.items(), key=lambda kv: (-kv[1]["flake_rate"], -kv[1]["fails"], kv[0])))


# ------------------------------------------------------------------ quarantine ---

def _qfile(tests_dir: Path) -> Path:
    d = Path(tests_dir)
    return (d if d.is_dir() else d.parent) / ".infinitebuild-quarantine.json"


def quarantined(tests_dir: Path) -> dict[str, dict]:
    f = _qfile(tests_dir)
    try:
        d = json.loads(f.read_text()) if f.exists() else {}
        return {_key(k): v for k, v in d.items() if isinstance(v, dict)}
    except (OSError, ValueError):
        return {}


def _save(tests_dir: Path, q: dict) -> None:
    _qfile(tests_dir).write_text(json.dumps(dict(sorted(q.items())), indent=2) + "\n")


def add(tests_dir: Path, test: str, reason: str = "", by: str = "person") -> str:
    k = _key(test)
    if by != "person":  # agents need evidence: recorded flakiness, not just failures
        s = stats(tests_dir).get(k)
        if not s or s["flaky"] < 2:
            raise PermissionError(f"{k} has {s['flaky'] if s else 0} recorded flaky run(s): only tests that "
                                  "flaked at least twice can be quarantined by an agent. A test that just fails "
                                  "is a bug to fix (or for a person to quarantine with `infinitebuild quarantine add`).")
    q = quarantined(tests_dir)
    q[k] = {"reason": str(reason)[:300] or "flaky", "since": time.time(), "by": by}
    _save(tests_dir, q)
    from .policy import audit
    audit({"via": by, "tool": "quarantine_add", "args": {"test": k, "reason": str(reason)[:120]}, "outcome": "ok"})
    return f"{k} is quarantined: it still runs and is reported, but its failures don't fail the suite"


def remove(tests_dir: Path, test: str) -> str:
    q = quarantined(tests_dir)
    k = _key(test)
    if q.pop(k, None) is None:
        return f"{k} wasn't quarantined"
    _save(tests_dir, q)
    return f"{k} is back: its failures count again"


def auto(tests_dir: Path, rate: float = AUTO_RATE, min_runs: int = AUTO_MIN_RUNS,
         release_after: int = RELEASE_STREAK) -> dict:
    """Quarantine tests that flake too often; release quarantined ones after a clean streak."""
    q, st = quarantined(tests_dir), stats(tests_dir)
    added, released = [], []
    for k, s in st.items():
        if k not in q and s["runs"] >= min_runs and s["flake_rate"] >= rate:
            q[k] = {"reason": f"flaky in {s['flaky']} of the last {s['runs']} runs", "since": time.time(), "by": "auto"}
            added.append(k)
        elif k in q and q[k].get("by") == "auto" and s["clean_streak"] >= release_after:
            q.pop(k)
            released.append(k)
    if added or released:
        _save(tests_dir, q)
    return {"quarantined": added, "released": released}


def apply_to_suite(result: dict, tests_dir: Path) -> None:
    """Failures of quarantined tests are reported but don't count."""
    q = quarantined(tests_dir)
    if not q:
        return
    hidden = 0
    for s in result.get("summaries", []):
        if _key(s.get("file", "")) in q:
            s["quarantined"] = True
            hidden += s.get("failed", 0)
    if hidden:
        result["quarantined_failures"] = hidden
        result["failed"] = max(0, result.get("failed", 0) - hidden)


def describe(tests_dir: Path) -> str:
    st, q = stats(tests_dir), quarantined(tests_dir)
    if not st and not q:
        return "no test history yet (run the suite a few times)"
    lines = ["test                          runs  fails  flaky  rate  clean-streak"]
    for k, s in st.items():
        mark = "  🔒 quarantined" if k in q else ""
        lines.append(f"{k[:28]:<28} {s['runs']:>5} {s['fails']:>6} {s['flaky']:>6} {int(s['flake_rate'] * 100):>4}% "
                     f"{s['clean_streak']:>6}{mark}")
    for k, v in q.items():
        if k not in st:
            lines.append(f"{k[:28]:<28} (no runs yet)  🔒 quarantined")
    if q:
        lines.append("")
        lines += [f"🔒 {k}: {v.get('reason', '')} (by {v.get('by', '?')}, "
                  f"{time.strftime('%Y-%m-%d', time.localtime(v.get('since', 0)))})" for k, v in q.items()]
    return "\n".join(lines)


# ---------------------------------------------------------------------- bisect ---

def _git(cwd: Path, *args, timeout: float = 60) -> str:
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args[:2])}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def _commit(repo: Path, ref: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_./~^-]{1,100}", ref) or ref.startswith("-"):
        raise ValueError(f"not a commit: {ref!r}")
    return _git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")


def guess_range(tests_dir: Path, test: str) -> tuple[str | None, str | None]:
    """Last recorded passing commit and the first failing one after it, from the history."""
    rows = [r for r in history.load(tests_dir, test) if SHA.match(str(r.get("commit", "")))]
    good = bad = None
    for r in rows:
        if r["passed"] and not r.get("flaky"):
            good, bad = r["commit"], None
        elif bad is None and good is not None:
            bad = r["commit"]
    return good, bad


async def bisect(project: str | Path, test: str | Path, devs: list, good: str = "", bad: str = "HEAD",
                 repeats: int = 3, log=lambda m: None, max_steps: int = 12) -> dict:
    """Find the first commit at which `test` fails (any of `repeats` runs failing counts)."""
    from .agent import run_suite
    from .devloop import app_update
    repo = Path(_git(Path(project), "rev-parse", "--show-toplevel"))
    test = Path(test).resolve()
    if not test.exists():
        raise FileNotFoundError(test)
    tests_dir = test.parent
    if not good:
        good, guessed_bad = guess_range(tests_dir, test.name)
        if not good:
            raise ValueError("no passing commit recorded for this test: give good=<commit>")
        bad = guessed_bad or bad
    g, b = _commit(repo, good), _commit(repo, bad)
    try:
        _git(repo, "merge-base", "--is-ancestor", g, b)
    except RuntimeError:
        raise ValueError(f"{good} isn't an ancestor of {bad}") from None
    commits = _git(repo, "rev-list", "--reverse", "--ancestry-path", "--first-parent", f"{g}..{b}").splitlines()
    if not commits:
        raise ValueError("no commits between good and bad")
    repeats = max(1, min(int(repeats), 10))
    rel = Path(project).resolve().relative_to(repo) if Path(project).resolve() != repo else Path(".")
    tried: dict[str, dict] = {}
    work = Path(tempfile.mkdtemp(prefix="ib-bisect-"))

    async def verdict(sha: str) -> bool:
        """True if the test passes at sha every time."""
        wt = work / sha[:12]
        _git(repo, "worktree", "add", "--detach", "--force", str(wt), sha, timeout=300)
        try:
            log(f"bisect: building {sha[:12]}")
            await app_update(str(wt / rel), devs, force_build=True, log=log)
            fails, errors = 0, []
            for _ in range(repeats):
                r = await run_suite([test], devs, retries=0, report=False, runs_root=str(work / "runs"))
                fails += r["failed"]
                errors += [x.get("error") for s in r["summaries"] for x in s["results"] if not x["passed"]]
            subject = _git(repo, "log", "-1", "--format=%s", sha)[:120]
            tried[sha] = {"passed": fails == 0, "fails": fails, "runs": repeats * max(1, len(devs)),
                          "subject": subject, "error": (errors[0] or "")[:200] if errors else ""}
            log(f"bisect: {sha[:12]} {'good' if fails == 0 else 'bad'} ({fails} failing run(s))")
            return fails == 0
        finally:
            subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(wt)], capture_output=True)

    try:
        lo, hi = -1, len(commits) - 1     # commits[hi] is bad (given); everything <= lo is good
        steps = 0
        while hi - lo > 1 and steps < max_steps:
            mid = (lo + hi) // 2
            if await verdict(commits[mid]):
                lo = mid
            else:
                hi = mid
            steps += 1
        if commits[hi] not in tried:      # confirm the answer really fails
            await verdict(commits[hi])
        first = commits[hi]
        conclusive = hi - lo == 1 and not tried[first]["passed"]
    finally:
        shutil.rmtree(work, ignore_errors=True)
        subprocess.run(["git", "-C", str(repo), "worktree", "prune"], capture_output=True)
    return {"test": test.name, "first_bad": first, "subject": tried[first]["subject"], "conclusive": conclusive,
            "good": g, "bad": b, "commits": len(commits), "tested": len(tried), "repeats": repeats,
            "tried": [{"commit": c, **tried[c]} for c in commits if c in tried],
            "files": _git(repo, "show", "--stat", "--format=", first).splitlines()[-15:]}


def format_bisect(r: dict) -> str:
    head = (f"{'🎯' if r['conclusive'] else '❔'} {r['test']} first fails at {r['first_bad'][:12]} "
            f"\"{r['subject']}\" ({r['tested']} of {r['commits']} commits built, each run {r['repeats']}x)")
    lines = [head]
    if not r["conclusive"]:
        lines.append("  not conclusive: the step limit was reached or the last commit passed; widen the range")
    for t in r["tried"]:
        lines.append(f"  {'✓' if t['passed'] else '✗'} {t['commit'][:12]} {t['subject'][:60]}"
                     + (f" — {t['fails']}/{t['runs']} runs failed: {t['error'][:80]}" if not t["passed"] else ""))
    if r.get("files"):
        lines.append("  changed in that commit:\n" + "\n".join("    " + f for f in r["files"]))
    return "\n".join(lines)
