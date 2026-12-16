"""Test history: every result is saved with the git commit it ran on, so InfiniteBuild can say
which change broke a test and which tests are flaky.

Stored next to the tests: <tests folder>/.infinitebuild-history.jsonl (add it to .gitignore if
you'd rather not commit it).
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path


def _git(cwd: Path, *args) -> str:
    try:
        r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def commit_of(folder: Path) -> dict:
    sha = _git(folder, "rev-parse", "HEAD")
    if not sha:
        return {}
    dirty = bool(_git(folder, "status", "--porcelain", "--untracked-files=no"))
    return {"commit": sha[:12], "dirty": dirty, "subject": _git(folder, "log", "-1", "--format=%s")[:120]}


def _file(tests_dir: Path) -> Path:
    return (tests_dir if tests_dir.is_dir() else tests_dir.parent) / ".infinitebuild-history.jsonl"


def record(tests_dir: Path, suite: dict) -> None:
    tests_dir = Path(tests_dir)
    c = commit_of(tests_dir if tests_dir.is_dir() else tests_dir.parent)
    now = time.time()
    rows = []
    for s in suite["summaries"]:
        for r in s["results"]:
            rows.append({"time": now, "test": Path(s["file"]).name, "device": r["serial"], "passed": r["passed"],
                         "flaky": bool(r.get("flaky")), "error": (r.get("error") or "")[:300], **c})
    if rows:
        with _file(tests_dir).open("a") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")


def load(tests_dir: Path, test: str | None = None) -> list[dict]:
    f = _file(Path(tests_dir))
    if not f.exists():
        return []
    out = []
    for ln in f.read_text().splitlines():
        try:
            row = json.loads(ln)
        except ValueError:
            continue
        if test is None or row["test"] in (test, Path(test).name, f"{test}.yaml"):
            out.append(row)
    return out


def flaky_tests(tests_dir: Path, last: int = 200) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in load(tests_dir)[-last:]:
        if row["flaky"]:
            out[row["test"]] = out.get(row["test"], 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def breaking_change(tests_dir: Path, test: str) -> str:
    """Last commit where the test passed and the first where it failed after that."""
    rows = [r for r in load(tests_dir, test) if r.get("commit")]
    if not rows:
        return f"no history for {test} with git commits yet (run the tests in a git repository)"
    last_fail = None
    for i in range(len(rows) - 1, -1, -1):
        if not rows[i]["passed"] and not rows[i]["flaky"]:
            last_fail = i
            break
    if last_fail is None:
        return f"{test} hasn't failed in its recorded history ({len(rows)} runs)"
    first_fail = last_fail
    while first_fail > 0 and not rows[first_fail - 1]["passed"]:
        first_fail -= 1
    good = rows[first_fail - 1] if first_fail > 0 else None
    bad = rows[first_fail]
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(bad["time"]))
    lines = [f"{test} started failing at {bad['commit']}{' (with uncommitted changes)' if bad['dirty'] else ''} "
             f"\"{bad.get('subject', '')}\" on {when}: {bad['error'][:160]}"]
    if not good:
        lines.append("It has failed since its first recorded run.")
        return "\n".join(lines)
    lines.append(f"Last passed at {good['commit']}{' (with uncommitted changes)' if good['dirty'] else ''} "
                 f"\"{good.get('subject', '')}\".")
    folder = Path(tests_dir) if Path(tests_dir).is_dir() else Path(tests_dir).parent
    sha = re.compile(r"[0-9a-f]{7,40}")
    if not (sha.fullmatch(str(good["commit"])) and sha.fullmatch(str(bad["commit"]))):
        lines.append("(the recorded commits don't look like commit ids, so they weren't compared)")
        return "\n".join(lines)   # history is a file in the repository: anyone can edit it
    if good["commit"] != bad["commit"]:
        log = _git(folder, "log", "--oneline", f"{good['commit']}..{bad['commit']}")
        if log:
            lines.append("Commits in between (newest first):\n" + "\n".join("  " + ln for ln in log.splitlines()[:30]))
            files = _git(folder, "diff", "--stat", good["commit"], bad["commit"])
            if files:
                lines.append("Files changed:\n" + "\n".join("  " + ln for ln in files.splitlines()[-25:]))
    elif bad["dirty"]:
        lines.append("Same commit: the change that broke it is in the uncommitted edits (git diff shows them).")
    return "\n".join(lines)
