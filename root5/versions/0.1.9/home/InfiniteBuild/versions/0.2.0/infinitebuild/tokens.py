"""Scoped, expiring API tokens for the server API and MCP over HTTP.

    infinitebuild token create ci-bot --scope control --expires 8h
    infinitebuild token list
    infinitebuild token revoke ci-bot

Scopes:  observe  look only (screens, status, reports, audit)
         control  + drive devices, run tests, look/check tickets with a given build
         admin    + build your project, outbound tools, device shell, uploads
Only a hash of each token is stored (~/.infinitebuild/tokens.json, readable only by you); the token
itself is shown once. The old single server token keeps working as an admin token.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
SCOPES = ("observe", "control", "admin")
PREFIX = "ibt_"


def _file() -> Path:
    return HOME / "tokens.json"


def _load() -> dict:
    try:
        return json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=1)
    tmp.replace(_file())


def _hash(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


def parse_duration(s: str) -> float:
    m = re.fullmatch(r"(\d+)\s*([mhdw])", (s or "").strip().lower())
    if not m:
        raise ValueError("expiry like 30m, 8h, 7d or 2w")
    return int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400, "w": 604800}[m.group(2)]


def create(name: str, scope: str = "control", expires: str = "30d") -> str:
    if scope not in SCOPES:
        raise ValueError(f"scope is one of {', '.join(SCOPES)}")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", name):
        raise ValueError("name: letters, digits, . _ - (up to 40)")
    secs = parse_duration(expires)
    if secs > 90 * 86400:
        raise ValueError("tokens last at most 90 days; make a new one when it runs out")
    tok = PREFIX + secrets.token_urlsafe(32)
    with _locked():
        d = _load()
        d[name] = {"hash": _hash(tok), "scope": scope, "created": time.time(), "expires": time.time() + secs,
                   "last_used": None}
        _save(d)
    from .policy import audit
    audit({"via": "cli", "tool": "token_create", "args": {"name": name, "scope": scope, "expires": expires},
           "outcome": "ok"})
    return tok


def revoke(name: str) -> bool:
    with _locked():
        d = _load()
        if name not in d:
            return False
        del d[name]
        _save(d)
    from .policy import audit
    audit({"via": "cli", "tool": "token_revoke", "args": {"name": name}, "outcome": "ok"})
    return True


def listing() -> list[dict]:
    now = time.time()
    return [{"name": n, "scope": v["scope"], "expires_in_h": round((v["expires"] - now) / 3600, 1),
             "expired": v["expires"] < now, "last_used": v.get("last_used")} for n, v in sorted(_load().items())]


def check(presented: str, legacy: str | None = None) -> tuple[str | None, str]:
    """(scope or None, who). Constant-time against every stored hash; the legacy token is admin."""
    presented = (presented or "").removeprefix("Bearer ").strip()
    if not presented:
        return None, ""
    if legacy and hmac.compare_digest(presented.encode(), legacy.encode()):
        return "admin", "server-token"
    h = _hash(presented)
    d = _load()
    hit = None
    for name, v in d.items():
        if hmac.compare_digest(h, v.get("hash", "")):
            hit = name
    if not hit:
        return None, ""
    v = d[hit]
    if v["expires"] < time.time():
        return None, f"{hit} (expired)"
    _touch(hit)
    return v["scope"], hit


def _touch(name: str) -> None:
    """Record last use under the lock, re-reading the file, so a revoke that happened meanwhile sticks."""
    try:
        with _locked():
            d = _load()
            if name in d:
                d[name]["last_used"] = time.strftime("%Y-%m-%d %H:%M")
                _save(d)
    except OSError:
        pass


def _locked():
    from .plat import file_lock
    from .policy import HOME
    return file_lock(Path(HOME) / "tokens.lock")


def route_scope(method: str, path: str) -> str:
    """What a REST call needs."""
    if method in ("GET", "HEAD"):
        return "observe"
    if path.startswith("/api/v1/builds") or path.endswith("/close"):
        return "admin"
    return "control"
