"""Anonymous usage statistics for InfiniteBuild, sent to PostHog. OFF unless a person turns it on.

What a report holds (see it yourself with `infinitebuild telemetry show`):
  * InfiniteBuild version, operating system, CPU type, Python version, device backend, policy profile
  * how many times each tool ran that day, how many were blocked, and error TYPES (e.g. "TimeoutError
    in tap"): never arguments, messages, file paths, screenshots, app traffic, test names or tickets
  * roughly how many devices ran (0, 1-5, 6-20, 21-50, 51+)
  * a random install id made on this computer (not tied to you, your account or your machine)

It is never sent when: it's off (the default), the policy profile is safe or locked, the policy is
offline or lists `telemetry` under deny, DO_NOT_TRACK=1, or INFINITEBUILD_TELEMETRY=0. Turning it on
needs a person at a terminal (`infinitebuild telemetry on`) or the dashboard: an agent can't. Every
report passes the data-loss check first and is written to the audit log.
"""
from __future__ import annotations

import json
import os
import platform
import secrets
import sys
import threading
import time
import uuid
from pathlib import Path

HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
STATE = HOME / "telemetry.json"
COUNTS = HOME / "telemetry_counts.json"
# The project token is public by design (it can only add events, not read them).
PROJECT_TOKEN = "phc_CHV3HgYWBXBcMUdwhtx6Aa7nfWtiPA5syV7qS7RtvRhS"   # InfiniteBuild project, PostHog EU
HOST = "https://eu.i.posthog.com"
EVERY = 6 * 3600     # at most one report per 6 hours

_lock = threading.Lock()
_mem: dict = {"tools": {}, "blocked": 0, "errors": {}, "devices": 0}
_since_save = 0


def _token() -> str:
    return os.environ.get("INFINITEBUILD_TELEMETRY_TOKEN", PROJECT_TOKEN).strip()


def _host() -> str:
    h = os.environ.get("INFINITEBUILD_TELEMETRY_HOST", HOST).rstrip("/")
    if h.startswith("https://") or h.startswith(("http://127.0.0.1", "http://localhost")):
        return h
    raise ValueError("telemetry host must be https")


def _state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _save_state(st: dict) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    fd = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(st, f)


def why_off() -> str | None:
    """Why nothing is sent, or None when reports are on."""
    if not _state().get("enabled"):
        return "off (the default); a person can turn it on with `infinitebuild telemetry on`"
    if os.environ.get("DO_NOT_TRACK") == "1" or os.environ.get("INFINITEBUILD_TELEMETRY") == "0":
        return "off: DO_NOT_TRACK / INFINITEBUILD_TELEMETRY=0 is set"
    from .policy import allowed, load
    if not allowed("telemetry"):
        return f"off: the policy ({load()['profile']} profile or a deny/offline setting) doesn't allow it"
    if not _token():
        return "on, but this build has no PostHog project token yet, so nothing is sent"
    return None


def enable(on: bool, by: str = "cli") -> str:
    st = _state()
    st["enabled"] = bool(on)
    st.setdefault("id", str(uuid.uuid4()))
    st["changed"] = time.strftime("%Y-%m-%d %H:%M")
    _save_state(st)
    _on_cache.update(at=time.monotonic(), on=bool(on))
    if not on:
        with _lock:
            _mem.update(tools={}, blocked=0, errors={}, devices=0)
        COUNTS.unlink(missing_ok=True)   # off: forget what was counted
    from .policy import audit
    audit({"via": by, "tool": "telemetry", "args": {"on": bool(on)}, "outcome": "ok"})
    return status()


def status() -> str:
    w = why_off()
    if w:
        return f"usage statistics: {w}"
    return (f"usage statistics: on (anonymous id {_state().get('id', '?')[:8]}…), at most every "
            f"{EVERY // 3600} hours to {_host()}. See exactly what's sent: infinitebuild telemetry show")


# ===================================================================== counting ===
_on_cache = {"at": 0.0, "on": False}


def _counting() -> bool:
    """Off means nothing is counted at all (checked at most every few seconds)."""
    if time.monotonic() - _on_cache["at"] > 5:
        _on_cache.update(at=time.monotonic(), on=bool(_state().get("enabled")))
    return _on_cache["on"]


def note_tool(tool: str, outcome: str) -> None:
    """Called for every tool call: only the tool's NAME and whether it ran, was blocked or failed."""
    global _since_save
    if not _counting():
        return
    with _lock:
        if outcome == "blocked":
            _mem["blocked"] += 1
        else:
            _mem["tools"][tool] = _mem["tools"].get(tool, 0) + 1
        _since_save += 1
        save = _since_save >= 25
    if save:
        _persist()
        maybe_send()


def note_error(exc: BaseException, tool: str) -> None:
    if not _counting():
        return
    key = f"{type(exc).__name__} in {tool}"[:80]
    with _lock:
        _mem["errors"][key] = _mem["errors"].get(key, 0) + 1


def note_devices(n: int) -> None:
    if not _counting():
        return
    with _lock:
        _mem["devices"] = max(_mem["devices"], int(n))


def _persist() -> None:
    global _since_save
    with _lock:
        snap = json.loads(json.dumps(_mem))
        _mem.update(tools={}, blocked=0, errors={}, devices=0)
        _since_save = 0
    if why_off() and not _state().get("enabled"):
        return   # off: nothing is even kept
    try:
        stored = json.loads(COUNTS.read_text())
    except (OSError, ValueError):
        stored = {"tools": {}, "blocked": 0, "errors": {}, "devices": 0}
    for k, v in snap["tools"].items():
        stored["tools"][k] = stored["tools"].get(k, 0) + v
    for k, v in snap["errors"].items():
        stored["errors"][k] = stored["errors"].get(k, 0) + v
    stored["blocked"] += snap["blocked"]
    stored["devices"] = max(stored.get("devices", 0), snap["devices"])
    HOME.mkdir(parents=True, exist_ok=True)
    fd = os.open(COUNTS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(stored, f)


def _bucket(n: int) -> str:
    return "0" if n <= 0 else "1-5" if n <= 5 else "6-20" if n <= 20 else "21-50" if n <= 50 else "51+"


def _uuid7() -> str:
    ms = int(time.time() * 1000)
    rnd = secrets.randbits(74)
    val = (ms << 80) | (0x7 << 76) | ((rnd >> 62) << 64) | (0b10 << 62) | (rnd & ((1 << 62) - 1))
    return str(uuid.UUID(int=val))


def pending_payload() -> dict:
    """Exactly what the next report would send."""
    _persist()
    from . import __version__
    from .policy import load
    try:
        stored = json.loads(COUNTS.read_text())
    except (OSError, ValueError):
        stored = {"tools": {}, "blocked": 0, "errors": {}, "devices": 0}
    try:
        from .plat import default_backend
        backend = default_backend()
    except Exception:  # noqa: BLE001
        backend = "?"
    props = {"version": __version__, "os": platform.system(), "arch": platform.machine(),
             "python": ".".join(map(str, sys.version_info[:2])), "backend": backend, "profile": load()["profile"],
             "tools": dict(sorted(stored["tools"].items())[:200]), "blocked_calls": stored["blocked"],
             "errors": dict(sorted(stored["errors"].items())[:50]), "devices": _bucket(stored.get("devices", 0)),
             "$process_person_profile": False, "$lib": "infinitebuild"}
    return {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "batch": [
        {"event": "infinitebuild_usage", "uuid": _uuid7(), "distinct_id": _state().get("id", "anonymous"),
         "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "properties": props}]}


# ====================================================================== sending ===
def maybe_send(force: bool = False, wait: bool = False) -> str:
    """Send a report if it's on and the last one was long enough ago. Never raises, never blocks
    a tool call (it runs in the background unless wait=True)."""
    if why_off():
        return why_off()
    st = _state()
    if not force and time.time() - st.get("last_sent", 0) < EVERY:
        return "not due yet"
    st["last_sent"] = time.time()
    _save_state(st)
    t = threading.Thread(target=_send, daemon=True)
    t.start()
    if wait:
        t.join(15)
    return "sending"


def _send() -> None:
    from .policy import audit
    try:
        payload = pending_payload()
        from .dlp import scan
        hits = scan(payload, extra_secrets=None)
        if hits:   # nothing that looks like a secret ever leaves, even by accident
            audit({"via": "telemetry", "tool": "telemetry_send", "outcome": "blocked",
                   "why": f"data-loss check matched {hits[0]['kind']}"})
            return
        import urllib.request
        body = json.dumps(payload).encode()
        req = urllib.request.Request(f"{_host()}/i/v1/analytics/events", data=body, method="POST", headers={
            "Authorization": f"Bearer {_token()}", "Content-Type": "application/json",
            "User-Agent": "infinitebuild-telemetry", "PostHog-Sdk-Info": "infinitebuild/1",
            "PostHog-Request-Id": str(uuid.uuid4()), "PostHog-Attempt": "1",
            "PostHog-Request-Timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        with urllib.request.urlopen(req, timeout=10) as r:  # nosec B310 - https (or loopback in tests) only
            ok = 200 <= r.status < 300
        if ok:
            COUNTS.unlink(missing_ok=True)
        audit({"via": "telemetry", "tool": "telemetry_send", "outcome": "ok" if ok else "error",
               "args": {"bytes": len(body), "host": _host()}})
    except Exception as e:  # noqa: BLE001 - statistics must never break anything
        try:
            audit({"via": "telemetry", "tool": "telemetry_send", "outcome": "error", "error": type(e).__name__})
        except Exception:  # noqa: BLE001
            pass
