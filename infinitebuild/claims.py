"""Device claims: several Claude sessions (or people) share one fleet without taking over
each other's devices.

A session claims devices; other sessions skip them when they say "all" and get a clear
error if they name one. Claims end when the session releases them or its process exits
(stale claims are cleaned up automatically).
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
FILE = HOME / "claims.json"


def session_id() -> str:
    """Who is asking: an explicit name, else the git worktree (or folder) + this process."""
    if os.environ.get("INFINITEBUILD_SESSION"):
        return os.environ["INFINITEBUILD_SESSION"]
    where = os.getcwd()
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=3)
        if r.returncode == 0:
            where = r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return f"{Path(where).name}#{os.getpid()}"


def _alive(owner: dict) -> bool:
    pid = owner.get("pid")
    if not pid:
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


@contextmanager
def _locked():
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / ".claims.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            data = json.loads(FILE.read_text()) if FILE.exists() else {}
        except ValueError:
            data = {}
        data = {s: o for s, o in data.items() if _alive(o)}   # drop claims of finished sessions
        yield data
        FILE.write_text(json.dumps(data, indent=1))


def all_claims() -> dict:
    with _locked() as d:
        return dict(d)


def claim(serials: list[str], me: str | None = None, note: str = "") -> tuple[list[str], dict]:
    me = me or session_id()
    got, taken = [], {}
    with _locked() as d:
        for s in serials:
            o = d.get(s)
            if o and o["owner"] != me:
                taken[s] = o["owner"]
                continue
            d[s] = {"owner": me, "pid": os.getpid() if not os.environ.get("INFINITEBUILD_SESSION") else None,
                    "since": time.time(), "note": note}
            got.append(s)
    return got, taken


def release(serials: list[str] | None = None, me: str | None = None, stale_only: bool = False) -> list[str]:
    me = me or session_id()
    out = []
    with _locked() as d:
        for s, o in list(d.items()):
            if stale_only:
                continue  # _locked already dropped the stale ones
            if o["owner"] == me and (serials is None or s in serials):
                del d[s]
                out.append(s)
    return out


def mine(me: str | None = None) -> list[str]:
    me = me or session_id()
    return [s for s, o in all_claims().items() if o["owner"] == me]


def filter_for(serials: list[str], explicit: bool, me: str | None = None) -> list[str]:
    """What this session may use. "all" means: my claimed devices if I have any, else every
    device nobody else has claimed. Naming someone else's device is an error."""
    me = me or session_id()
    cl = all_claims()
    if not explicit:
        my = [s for s in serials if cl.get(s, {}).get("owner") == me]
        return my or [s for s in serials if s not in cl]
    blocked = {s: cl[s]["owner"] for s in serials if s in cl and cl[s]["owner"] != me}
    if blocked:
        raise PermissionError("in use by another session: " + ", ".join(f"{s} ({o})" for s, o in blocked.items())
                              + ". Pick another device, or claim free ones with claim_devices")
    return serials
