"""Web hardening for the dashboard and the server.

- Host check (local mode): only localhost names are accepted, so a website can't reach the
  dashboard through DNS rebinding (a hostname that suddenly points at 127.0.0.1).
- Cross-site check: a request that changes something, and every WebSocket, must come from the
  dashboard's own page (Origin / Sec-Fetch-Site). A web page you visit can't send commands to it.
- Security headers: no framing (clickjacking), no MIME sniffing, no Referer (links carry tokens),
  no caching of API answers, and a Content-Security-Policy.
- Throttling: repeated failed logins or bad tokens from one address get 429 for a while.
"""
from __future__ import annotations

import os
import time
from collections import defaultdict, deque

from aiohttp import web

LOCAL_NAMES = {"localhost", "127.0.0.1", "::1", "[::1]"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# pages that may be opened from a link on another site (a chat, an email): navigations only
NAV_OK = ("/", "/tickets", "/login", "/health")
NAV_OK_PREFIX = ("/s/", "/c/", "/tickets/")


def _hostname(host: str) -> str:
    host = (host or "").strip().lower()
    if host.startswith("["):
        return host[: host.find("]") + 1]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def allowed_hosts() -> set[str]:
    extra = {h.strip().lower() for h in os.environ.get("INFINITEBUILD_ALLOWED_HOSTS", "").split(",") if h.strip()}
    return LOCAL_NAMES | extra


def _same_origin(req: web.Request, origin: str) -> bool:
    if not origin or origin == "null":
        return False
    host = req.headers.get("Host", "")
    return origin.lower() in (f"http://{host}".lower(), f"https://{host}".lower())


def check_request(req: web.Request, local_mode: bool, tunneled: bool = False) -> str | None:
    """Why this request must be refused, or None."""
    if local_mode and not tunneled and _hostname(req.headers.get("Host", "")) not in allowed_hosts():
        return "unexpected Host (only localhost; set INFINITEBUILD_ALLOWED_HOSTS to add names)"
    origin = req.headers.get("Origin")
    site = req.headers.get("Sec-Fetch-Site", "")
    upgrading = req.headers.get("Upgrade", "").lower() == "websocket"
    if upgrading or req.method not in SAFE_METHODS:
        if origin is not None and not _same_origin(req, origin):
            return "cross-site request refused"
        if site in ("cross-site", "same-site"):
            return "cross-site request refused"
    elif site == "cross-site":
        nav = req.headers.get("Sec-Fetch-Mode", "") == "navigate"
        if not (nav and (req.path in NAV_OK or req.path.startswith(NAV_OK_PREFIX))):
            return "cross-site request refused"
    return None


def add_headers(req: web.Request, resp: web.StreamResponse) -> None:
    h = resp.headers
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    h.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    h.setdefault("Content-Security-Policy",
                 "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                 "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                 "connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    if req.path.startswith(("/api", "/shot", "/c/", "/s/")):
        h.setdefault("Cache-Control", "no-store")
    if req.secure:
        h.setdefault("Strict-Transport-Security", "max-age=31536000")


class Throttle:
    """At most `limit` failures per `window` seconds from one address, then 429 for `lock` seconds."""

    def __init__(self, limit: int = 10, window: float = 300, lock: float = 600):
        self.limit, self.window, self.lock = limit, window, lock
        self.fails: dict[str, deque] = defaultdict(deque)
        self.locked: dict[str, float] = {}

    def blocked(self, who: str) -> bool:
        until = self.locked.get(who, 0)
        if until and time.monotonic() < until:
            return True
        self.locked.pop(who, None)
        return False

    def fail(self, who: str) -> None:
        q = self.fails[who]
        now = time.monotonic()
        q.append(now)
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            self.locked[who] = now + self.lock
            q.clear()

    def ok(self, who: str) -> None:
        self.fails.pop(who, None)


def client(req: web.Request) -> str:
    return req.remote or "?"
