"""Live web dashboard: every screen in a grid, click a screen to control it,
mirror actions to many devices at once, record a flow as a YAML test, and watch
API calls stream in. Optional logins for a shared team server."""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import shlex
import secrets
from urllib.parse import urlencode
import time
from pathlib import Path

import yaml
from aiohttp import web

from . import fleet, imaging, network
from .profiles import parse_mix

USERS = dict(u.split(":", 1) for u in os.environ.get("INFINITEBUILD_USERS", "").split(",") if ":" in u)
SESSIONS: dict[str, str] = {}
FILE_ROOTS = ("runs", "explore", "recordings", "ci-results", "baselines", "tests", "screenshots")

_shot_cache: dict[tuple[str, int], tuple[float, bytes]] = {}
_sizes: dict[str, tuple[int, int]] = {}
_recording: dict = {}


def local_key() -> str:
    """Secret that a browser must present in local mode. Apps inside an emulator reach this computer's
    localhost too (10.0.2.2), so being on loopback is not enough: only someone who can read
    ~/.infinitebuild (the user, Claude, the menu-bar app) can open the dashboard."""
    from .policy import HOME
    f = Path(HOME) / "dashboard.key"
    try:
        k = f.read_text().strip()
        if len(k) >= 32:
            return k
    except OSError:
        pass
    k = secrets.token_urlsafe(32)
    f.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(k)
    return k


def local_url(port: int | None = None, path: str = "/", **query) -> str:
    """The address to open the dashboard with (carries the local key once; the page then keeps a cookie)."""
    from urllib.parse import urlencode
    port = port or int(os.environ.get("INFINITEBUILD_PORT", "8787"))
    q = {"k": local_key(), **{k: v for k, v in query.items() if v}}
    return f"http://localhost:{port}{path}?{urlencode(q)}"


APP_HOOK: dict = {"show": None}   # set by the desktop app that hosts this dashboard


async def resting_api(req):
    """Devices that are paused or stopped because nobody used them (shown asleep; click wakes)."""
    from .backends import paused_serials
    from .resources import sleeping
    from .labels import all_labels
    labels = all_labels()
    out = [{"serial": s, "state": "stopped", "label": labels.get(s, "")} for s in sleeping()]
    out += [{"serial": s, "state": "paused", "label": labels.get(s, "")} for s in sorted(paused_serials())]
    return web.json_response(out)


async def wake_api(req):
    body = await req.json()
    serial = str(body.get("serial", ""))[:80]
    try:
        devs = await fleet.devices(serial, respect_claims=False, include_real=True)  # using it wakes it
    except Exception as e:  # noqa: BLE001
        return web.json_response({"error": str(e)[:300]}, status=400)
    return web.json_response({"woke": [d.serial for d in devs]})


async def app_show(req):
    """Bring the InfiniteBuild app's own window forward (focused on a device) instead of a browser tab."""
    show = APP_HOOK.get("show")
    if not show:
        return web.json_response({"shown": False}, status=404)
    try:
        body = await req.json()
    except Exception:  # noqa: BLE001
        body = {}
    device = str(body.get("device", ""))[:80]
    view = "device" if body.get("view") == "device" else ""
    await asyncio.to_thread(show, device, view)
    return web.json_response({"shown": True})


def ask_app_to_show(device: str = "", view: str = "", port: int | None = None) -> bool:
    """From another process (Claude's MCP server, the CLI): is the app running? Then show it there."""
    import urllib.request
    port = port or int(os.environ.get("INFINITEBUILD_PORT", "8787"))
    if USERS:
        return False
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/app/show", method="POST",
                                 data=json.dumps({"device": device, "view": view}).encode(),
                                 headers={"Content-Type": "application/json", "Host": f"localhost:{port}",
                                          "Cookie": f"ib_local={local_key()}"})
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback: never via a proxy
        with opener.open(req, timeout=5) as r:  # nosec B310 - loopback only
            return bool(json.loads(r.read()).get("shown"))
    except Exception:  # noqa: BLE001 - no app, or an older one
        return False


def _user(req: web.Request) -> str | None:
    if not USERS:
        k = req.cookies.get("ib_local", "")
        return "local" if k and hmac.compare_digest(k.encode(), local_key().encode()) else None
    return SESSIONS.get(req.cookies.get("df_session", ""))


from .websec import Throttle, add_headers, check_request, client
LOGINS = Throttle(limit=8, window=300, lock=900)


@web.middleware
async def hardening(req: web.Request, handler):
    """Refuse other websites' requests and DNS rebinding; security headers on every answer."""
    from .share import is_tunneled
    why = check_request(req, local_mode=not USERS, tunneled=is_tunneled(req))
    if why:
        from .policy import audit
        audit({"via": "dashboard", "tool": f"{req.method} {req.path}", "outcome": "blocked", "why": why,
               "origin": req.headers.get("Origin", ""), "host": req.headers.get("Host", "")})
        resp = web.Response(status=403, text=f"Forbidden: {why}")
    else:
        try:
            resp = await handler(req)
        except web.HTTPException as e:
            resp = e
    add_headers(req, resp)
    if isinstance(resp, web.HTTPException):
        raise resp
    return resp


@web.middleware
async def auth(req: web.Request, handler):
    from .share import control_ok, is_tunneled
    if req.path.startswith(("/s/", "/c/")):
        return await handler(req)  # share and control links check their own token
    ctl = req.cookies.get("ib_ctl", "")
    has_control = bool(ctl) and control_ok(ctl)
    if is_tunneled(req) and not has_control:
        # through an internet tunnel: only share links, or a valid private control link
        raise web.HTTPNotFound()
    if has_control or req.path in ("/login", "/health") or _user(req):
        return await handler(req)
    if not USERS and req.method == "GET" and not req.path.startswith(("/api", "/shot", "/ws")):
        k = req.query.get("k", "")
        if k and hmac.compare_digest(k.encode(), local_key().encode()):
            rest = {a: b for a, b in req.query.items() if a != "k"}
            resp = web.HTTPFound(req.path + (("?" + urlencode(rest)) if rest else ""))
            resp.set_cookie("ib_local", k, httponly=True, samesite="Strict", max_age=30 * 86400)
            raise resp
    if req.path.startswith(("/api", "/shot", "/ws")):
        raise web.HTTPUnauthorized()
    if not USERS:
        return web.Response(status=401, text=LOCAL_KEY_HTML, content_type="text/html")
    return web.Response(text=LOGIN_HTML, content_type="text/html")


LOCAL_KEY_HTML = """<!doctype html><meta charset=utf-8><title>InfiniteBuild</title>
<body style="font:15px system-ui;max-width:520px;margin:80px auto;color:#ddd;background:#111">
<h2>Open InfiniteBuild from the app</h2>
<p>For safety, this page only opens from the menu-bar app, from Claude, or with
<code>infinitebuild open</code> in a terminal. Apps running inside the emulators can reach this
address too, so a plain localhost link isn't enough.</p></body>"""


async def login(req: web.Request):
    who = client(req)
    form = await req.post()
    u, p = str(form.get("user", "")), str(form.get("password", ""))
    if LOGINS.blocked(who) or LOGINS.blocked("user:" + u):
        return web.Response(status=429, text="Too many failed logins; try again in 15 minutes")
    if u in USERS and hmac.compare_digest(USERS[u].encode(), p.encode()):
        LOGINS.ok("user:" + u)   # the address keeps its count: one account can't reset guessing at others
        tok = secrets.token_urlsafe(32)
        SESSIONS[tok] = u
        resp = web.HTTPFound("/")
        resp.set_cookie("df_session", tok, httponly=True, samesite="Strict", secure=req.secure, max_age=7 * 86400)
        raise resp
    LOGINS.fail(who)
    LOGINS.fail("user:" + u)
    from .policy import audit
    audit({"via": "dashboard", "tool": "login", "outcome": "blocked", "why": "wrong user or password", "from": who})
    return web.Response(text=LOGIN_HTML.replace("<!--err-->", "<p class=err>Wrong user or password</p>"),
                        content_type="text/html")


async def index(req):
    return web.Response(text=HTML_FILE.read_text().replace("__USER__", _user(req) or ""), content_type="text/html",
                        headers={"Cache-Control": "no-store"})


def _profile_for(kind: str, w: int, h: int, name: str = "") -> str:
    from .profiles import ANDROID, WEB
    if kind == "ios":
        from .ios import _profile_from_name
        p = _profile_from_name(name)
        return "ios-" + p if p != "ios" else "ios"
    if kind == "web":
        for name, o in WEB.items():
            if (o["viewport"]["width"], o["viewport"]["height"]) == (w, h):
                return "web-" + name
        return "web"
    for name, (pw, ph, _) in ANDROID.items():
        if (pw, ph) == (w, h):
            return name
    return "custom"


def _kind(d) -> str:
    return "web" if fleet.is_web(d) else "ios" if fleet.is_ios(d) else "android"


async def profiles_api(req):
    from .profiles import ANDROID, SUNMI, WEB
    def row(name, w, h, label, group):
        return {"name": name, "w": w, "h": h, "label": label, "group": group}
    labels = {"phone": "Phone", "phone-small": "Small phone", "tablet": "Tablet", "tablet-land": "Tablet (landscape)",
              "pos": "POS 14\" counter", "kds": "Kitchen display"}
    rows = [row(n, w, h, labels.get(n, n), "Android") for n, (w, h, _) in ANDROID.items() if n not in SUNMI]
    rows += [row(n, w, h, f"Sunmi {m}", "Sunmi POS") for n, (w, h, _, m) in SUNMI.items()]
    from .ios import IOS_PROFILES, available as ios_ok
    ios_sizes = {"iphone": (1179, 2556), "iphone-pro": (1206, 2622), "iphone-pro-max": (1320, 2868),
                 "iphone-se": (750, 1334), "ipad": (1640, 2360), "ipad-pro": (2064, 2752), "ipad-mini": (1488, 2266)}
    rows += [dict(row("ios-" + n, *ios_sizes.get(n, (1179, 2556)), label + ("" if ios_ok() else " (needs Xcode)"), "iOS simulator"),
                  disabled=not ios_ok()) for n, (label, _) in IOS_PROFILES.items()]
    rows += [row("web-" + n, o["viewport"]["width"], o["viewport"]["height"], n.capitalize(), "Web browser")
             for n, o in WEB.items()]
    return web.json_response(rows)


async def install_api(req):
    """Upload an APK (multipart: serials=..., file=...) and install it on those devices."""
    import tempfile
    from .devloop import smart_install
    reader = await req.multipart()
    serials, path, name = [], None, "app.apk"
    async for part in reader:
        if part.name == "serials":
            serials = [x for x in (await part.text()).split(",") if x]
        elif part.name == "file":
            name = os.path.basename(part.filename or "app.apk")
            ext = os.path.splitext(name.lower())[1]
            if ext not in (".apk", ".apks", ".ipa", ".zip"):
                return web.json_response({"error": "install an .apk (Android) or .ipa / zipped .app (iOS simulator)"}, status=400)
            fd, path = tempfile.mkstemp(suffix=ext, prefix="df-upload-")
            with os.fdopen(fd, "wb") as f:
                while chunk := await part.read_chunk(1 << 20):
                    f.write(chunk)
    if not path or not serials:
        return web.json_response({"error": "need an APK and at least one device"}, status=400)
    devs = [d for d in await fleet.devices(",".join(serials), respect_claims=False, include_real=True) if not fleet.is_web(d)]
    is_ios_pkg = path.endswith((".ipa", ".zip"))
    try:
        if is_ios_pkg:
            ios = [d for d in devs if fleet.is_ios(d)]
            res = await fleet.gather_limited((d.install(path) for d in ios), 5)
            r = {"fastdeploy": [d.serial for d, x in zip(ios, res) if not isinstance(x, BaseException)], "full": [],
                 "skipped": [], "failed": [f"{d.serial}: {x}" for d, x in zip(ios, res) if isinstance(x, BaseException)]}
            if not ios:
                r["failed"].append("no iOS simulator selected for an iOS app")
        else:
            r = await smart_install(path, [d for d in devs if not fleet.is_ios(d)])
    finally:
        os.unlink(path)
    return web.json_response({"file": name, "installed": len(r["fastdeploy"]) + len(r["full"]),
                              "skipped": len(r["skipped"]), "failed": r["failed"]})


async def screenshot_api(req):
    """Full-resolution PNG of one device, also saved to ./screenshots/."""
    serial = req.match_info["serial"]
    devs = await fleet.devices(serial, respect_claims=False, include_real=True)
    if not devs:
        raise web.HTTPNotFound()
    png = await devs[0].screenshot()
    label = __import__("infinitebuild.labels", fromlist=["get"]).get(serial)
    import re as _re
    base = _re.sub(r"[^A-Za-z0-9._-]", "_", label or serial).lstrip(".") or "device"
    name = f"{base}-{time.strftime('%Y%m%d-%H%M%S')}.png"
    out = Path("screenshots")
    out.mkdir(exist_ok=True)
    (out / name).write_bytes(png)
    return web.Response(body=png, content_type="image/png",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})


async def update_status(req):
    from . import updater
    st = await asyncio.to_thread(updater.check, req.query.get("force") == "1")
    return web.json_response(st)


async def update_run(req):
    """Install the newest release (or go back one), then restart this process."""
    from . import updater
    action = (await req.json()).get("action", "apply")
    try:
        fn = updater.apply if action == "apply" else updater.rollback
        r = await asyncio.to_thread(fn, lambda m: None)
    except Exception as e:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(e)}, status=400)

    def restart():
        import sys as _sys
        cmd = (updater.restart_command() if "infinitebuild.macapp" in _sys.modules
               else [_sys.executable, "-m", "infinitebuild"] + _sys.argv[1:])
        os.execv(cmd[0], cmd)
    asyncio.get_running_loop().call_later(1.0, restart)
    return web.json_response({"ok": True, **r})


async def watch_api(req):
    from .agent import DF_HOME as H
    try:
        return web.json_response(json.loads((H / "watch.json").read_text()))
    except (OSError, ValueError):
        return web.json_response({})


async def receipts_api(req):
    from .printer import list_receipts
    return web.json_response(list_receipts(float(req.query.get("since", 0)), req.query.get("q") or None, 60))


async def receipt_png(req):
    from .printer import RECEIPTS
    import re as _re
    rid = req.match_info["id"]
    if not _re.fullmatch(r"[A-Za-z0-9_-]{1,80}", rid):
        raise web.HTTPNotFound()
    f = RECEIPTS / f"{rid}.png"
    if not f.exists():
        raise web.HTTPNotFound()
    return web.FileResponse(f, headers={"Cache-Control": "max-age=3600"})


async def printer_test_api(req):
    """Print a sample receipt through the real printer port (checks the whole path)."""
    from .printer import BASE_PORT, sample_receipt_bytes
    r, w = await asyncio.open_connection("127.0.0.1", BASE_PORT)
    w.write(sample_receipt_bytes(str(int(time.time()) % 10000)))
    await w.drain()
    w.close()
    return web.json_response({"ok": True})


async def label_api(req):
    from .labels import set_label
    body = await req.json()
    set_label(body["serial"], body.get("name", ""))
    return web.json_response({"ok": True})


async def screen_api(req):
    """Switch devices to another type: Android profiles resize the screen in place
    (no reboot); web profiles change the browser viewport."""
    from .profiles import ANDROID, WEB
    from .stream import HUB
    body = await req.json()
    prof = body["profile"]
    devs = await fleet.devices(",".join(body["serials"]), respect_claims=False, include_real=True)

    async def one(d):
        if fleet.is_ios(d):
            raise ValueError("iOS simulators have a fixed screen: add a different iOS model instead")
        if fleet.is_web(d):
            name = prof.removeprefix("web-")
            if name not in WEB:
                raise ValueError(f"{prof} is not a web profile")
            await d.page.set_viewport_size(WEB[name]["viewport"])
        elif prof == "original":
            await d.set_screen()
        else:
            if prof not in ANDROID:
                raise ValueError(f"{prof} is not an Android profile")
            await d.set_screen(*ANDROID[prof])
        _sizes.pop(d.serial, None)
        await HUB.reset(d.serial)  # restart the video at the new size
    res = await fleet.gather_limited((one(d) for d in devs), 20)
    errors = [str(r) for r in res if isinstance(r, BaseException)]
    return web.json_response({"ok": len(devs) - len(errors), "errors": errors[:5]})


async def devices(req):
    devs = await fleet.devices("all", respect_claims=False, include_real=True, passive=True)

    async def size(d):
        if d.serial not in _sizes:
            try:  # one slow or stuck device must not hold up the whole list
                _sizes[d.serial] = await asyncio.wait_for(d.size(), 3)
            except Exception:  # noqa: BLE001 - includes the timeout; asked again on the next refresh
                return None
        return _sizes[d.serial]

    sizes = await asyncio.gather(*(size(d) for d in devs))
    from .labels import all_labels
    from .ios import list_devices
    labels = all_labels()
    ios_names = {"ios-" + x["udid"]: x["name"] for x in await list_devices()} if any(fleet.is_ios(d) for d in devs) else {}
    from .realdev import info as real_info, maybe_real
    async def real(d):
        if not maybe_real(d.serial):
            return {"real": False}
        try:
            return await asyncio.wait_for(real_info(d), 3)
        except Exception:  # noqa: BLE001
            return {"real": True}

    reals = await asyncio.gather(*(real(d) for d in devs))
    return web.json_response([
        {"serial": d.serial, "index": i, "kind": _kind(d),
         "w": s[0] if s else 0, "h": s[1] if s else 0,
         "profile": ("real" if r.get("real") else _profile_for(_kind(d), *(s or (0, 0)), ios_names.get(d.serial, ""))),
         "label": labels.get(d.serial, ""), "real": bool(r.get("real")), "model": r.get("model", ""),
         "battery": r.get("battery"), "connection": r.get("connection", ""), "android": r.get("android", "")}
        for i, (d, s, r) in enumerate(zip(devs, sizes, reals))])


async def shot(req):
    serial, width = req.match_info["serial"], int(req.query.get("w", 300))
    key = (serial, width)
    now = time.monotonic()
    if key in _shot_cache and now - _shot_cache[key][0] < 0.8:
        return web.Response(body=_shot_cache[key][1], content_type="image/jpeg")
    try:
        dev = (await fleet.devices(serial, respect_claims=False, include_real=True, passive=True))[0]
        jpg, _ = await dev.screenshot_jpeg(width, 70)
    except Exception:  # noqa: BLE001
        raise web.HTTPServiceUnavailable()
    _shot_cache[key] = (now, jpg)
    return web.Response(body=jpg, content_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def share_page(req):
    from .share import SHARE_HTML, get
    if not get(req.match_info["token"]):
        return web.Response(text="This link has expired or was stopped.", status=404)
    return web.Response(text=SHARE_HTML, content_type="text/html", headers={"Cache-Control": "no-store"})


async def share_devices(req):
    from .labels import get as label
    from .share import get
    sh = get(req.match_info["token"])
    if not sh:
        return web.json_response({"error": "This link has expired or was stopped."}, status=404)
    out = []
    for d in await fleet.devices(",".join(sh["devices"]), respect_claims=False, include_real=True, passive=True):
        try:
            w, h = await d.size()
        except Exception:  # noqa: BLE001
            w = h = 0
        kind = "web" if fleet.is_web(d) else "ios" if fleet.is_ios(d) else "android"
        out.append({"serial": d.serial, "label": label(d.serial), "kind": kind, "w": w, "h": h})
    return web.json_response({"devices": out, "expires": sh["expires"]})


async def control_link(req):
    """Opens the full dashboard from a private control link (sets a cookie that lasts as long as the link)."""
    import time as _t
    from .share import control_ok, get
    import re as _re
    tok = req.match_info["token"]
    if not _re.fullmatch(r"[A-Za-z0-9_-]{16,128}", tok) or not control_ok(tok):
        return web.Response(text="This link has expired or was stopped.", status=404)
    q = req.query_string
    resp = web.HTTPFound("/" + (f"?{q}" if q else ""))
    resp.set_cookie("ib_ctl", tok, httponly=True, samesite="Lax", secure=req.headers.get("X-Forwarded-Proto") == "https",
                    max_age=max(60, int(get(tok)["expires"] - _t.time())))
    raise resp


async def share_ws(req):
    from .share import get
    sh = get(req.match_info["token"])
    if not sh or req.match_info["serial"] not in sh["devices"]:
        raise web.HTTPNotFound()
    return await stream_ws(req)


async def stream_ws(req):
    """Live video for one device: H.264 frames (Android) or JPEG frames (web)."""
    import json as _json
    from .stream import HUB

    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1024 ** 2)
    await ws.prepare(req)
    devs = await fleet.devices(req.match_info["serial"], respect_claims=False, include_real=True)
    if not devs:
        await ws.send_str(_json.dumps({"type": "error", "error": "no such device"}))
        await ws.close()
        return ws
    dev = devs[0]
    q = await HUB.subscribe(dev)

    async def pump():
        while True:
            kind, data = await q.get()
            if kind == "config":
                await ws.send_str(data)
            elif kind == "error":
                await ws.send_str(_json.dumps({"type": "error", "error": data}))
                await ws.close()
                return
            else:
                await ws.send_bytes(bytes([kind]) + data)

    task = asyncio.create_task(pump())
    try:
        async for _ in ws:  # client never sends; this just waits for it to leave
            pass
    finally:
        task.cancel()
        HUB.unsubscribe(dev.serial, q)
    return ws


async def _record_step(dev, a: dict) -> None:
    if not _recording or dev.serial != _recording["serial"]:
        return
    steps = _recording["steps"]
    t = a["type"]
    if t == "tap":
        step = {"tap": {"xy": [int(a["x"]), int(a["y"])]}}
        try:
            hits = [e for e in await dev.ui_elements()
                    if e.bounds[0] <= a["x"] <= e.bounds[2] and e.bounds[1] <= a["y"] <= e.bounds[3]
                    and (e.text or e.desc or e.rid)]
            hits.sort(key=lambda e: (e.bounds[2] - e.bounds[0]) * (e.bounds[3] - e.bounds[1]))
            if hits:
                e = hits[0]
                step = {"tap": e.text or e.desc} if (e.text or e.desc) else {"tap": {"id": e.rid}}
        except Exception:  # noqa: BLE001
            pass
        steps.append(step)
    elif t == "text":
        steps.append({"type": a["text"]})
    elif t == "key":
        k = a["key"].upper()
        steps.append("back" if k == "BACK" else "home" if k == "HOME" else {"key": k})
    elif t == "swipe":
        steps.append({"swipe": [int(a["x1"]), int(a["y1"]), int(a["x2"]), int(a["y2"])]})
    elif t == "url":
        steps.append({"goto": a["url"]})


async def action(req):
    a = await req.json()
    from .policy import audit, _mask
    audit({"via": "dashboard", "tool": f"action:{a.get('type')}", "args": _mask(a), "outcome": "ok"})
    devs = await fleet.devices(",".join(a["serials"]), respect_claims=False, include_real=True)
    primary = devs[0] if devs else None

    async def do(d):
        t = a["type"]
        if t == "tap":
            # scale primary-device coordinates to each target's own screen size
            pw, ph = _sizes.get(primary.serial, (1, 1))
            dw, dh = _sizes.get(d.serial) or await d.size()
            await d.tap(a["x"] * dw / pw, a["y"] * dh / ph)
        elif t == "swipe":
            await d.swipe(a["x1"], a["y1"], a["x2"], a["y2"], 300)
        elif t == "text":
            await d.type_text(a["text"])
        elif t == "key" and a["key"] == "SETTINGS":
            if fleet.is_ios(d):
                await d.key("SETTINGS")
            elif not fleet.is_web(d):
                await d.shell("am start -a android.settings.SETTINGS")
        elif t == "key":
            await d.key(a["key"])
        elif t == "url":
            if d.serial.startswith("web-"):
                await d.goto(a["url"])
            else:
                url = str(a.get("url", ""))
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:[^\s'\"`\\]*", url) or len(url) > 4000:
                    raise ValueError("not a valid link")
                await d.shell("am start -a android.intent.action.VIEW -d " + shlex.quote(url))

    if primary:
        await _record_step(primary, a)
    res = await fleet.gather_limited((do(d) for d in devs), 50)
    errors = [str(r) for r in res if isinstance(r, BaseException)]
    return web.json_response({"ok": len(devs) - len(errors), "errors": errors[:5]})


async def record_start(req):
    body = await req.json()
    _recording.clear()
    _recording.update({"serial": body["serial"], "steps": ["launch"] if body.get("launch") else [],
                       "started": time.time(), "app": body.get("app", "")})
    return web.json_response({"recording": body["serial"]})


async def record_stop(req):
    if not _recording:
        return web.json_response({"error": "not recording"}, status=400)
    name = str((await req.json()).get("name") or f"recorded-{time.strftime('%Y%m%d-%H%M%S')}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", name) or ".." in name:
        return web.json_response({"error": "name: letters, digits, - _ . only"}, status=400)
    spec = {"name": name, "steps": _recording["steps"] + [{"assert_no_text": "has stopped"}]}
    if _recording.get("app"):
        spec["app"] = _recording["app"]
    path = Path("tests") / f"{name}.yaml"
    path.parent.mkdir(exist_ok=True)
    text = yaml.safe_dump(spec, sort_keys=False, allow_unicode=True)
    path.write_text(text)
    _recording.clear()
    return web.json_response({"path": str(path), "yaml": text})


async def flows(req):
    since = float(req.query.get("since", 0))
    rows = network.read_flows(req.query.get("device") or None, since, req.query.get("q") or None,
                              400 if req.query.get("errors") == "1" else None, 200)
    slim = [{k: r[k] for k in ("id", "device", "ts", "ms", "method", "url", "status", "error", "mock")}
            for r in rows]
    return web.json_response(slim)


async def flow_detail(req):
    r = network.get_flow(req.match_info["id"])
    return web.json_response(r or {})


async def fleet_up(req):
    from . import mcp_server
    body = await req.json()
    return web.json_response({"result": await mcp_server.fleet_up(body["mix"], body.get("url"))})


async def fleet_down(req):
    from . import mcp_server
    return web.json_response({"result": await mcp_server.fleet_down()})


async def files(req):
    base = os.path.realpath(os.getcwd())
    full = os.path.realpath(os.path.join(base, req.match_info["path"]))
    roots = [os.path.join(os.path.realpath(os.path.join(base, r)), "") for r in FILE_ROOTS]
    if not any(full.startswith(r) for r in roots) or not os.path.isfile(full):
        raise web.HTTPNotFound()
    return web.FileResponse(full)


async def security_api(req):
    from . import policy
    return web.json_response({"frozen": policy.frozen(), "approvals": policy.pending_approvals()})


def _from_browser(req) -> bool:
    """Approving, resuming and freezing must come from the dashboard page itself (a browser sends Origin)."""
    from .websec import _same_origin
    return _same_origin(req, req.headers.get("Origin", ""))


async def freeze_api(req):
    from . import policy
    if not _from_browser(req):
        raise web.HTTPForbidden(text="use the dashboard")
    policy.freeze("stopped from the dashboard", by="dashboard")
    return web.json_response({"ok": True})


async def telemetry_api(req):
    """Usage statistics on/off: only a person on the dashboard page can turn them on."""
    from . import telemetry
    if req.method == "POST":
        if not _from_browser(req):
            raise web.HTTPForbidden(text="use the dashboard")
        on = bool((await req.json()).get("on"))
        telemetry.enable(on, by="dashboard")
    return web.json_response({"status": telemetry.status(), "on": not telemetry.why_off(),
                              "payload": telemetry.pending_payload() if req.query.get("show") else None})


async def unfreeze_api(req):
    from . import policy
    if not _from_browser(req):
        raise web.HTTPForbidden(text="use the dashboard")
    policy.unfreeze(by="dashboard")
    return web.json_response({"ok": True})


async def approval_api(req):
    from . import policy
    if not _from_browser(req):
        raise web.HTTPForbidden(text="use the dashboard")
    ok = policy.decide(req.match_info["id"], req.match_info["verdict"] == "approve", by="dashboard")
    return web.json_response({"ok": ok}, status=200 if ok else 404)


async def health(req):
    """ok, plus proof that this is our dashboard: an HMAC of the caller's nonce with the local key."""
    n = req.query.get("nonce", "")[:64]
    h = {"X-IB-Proof": hmac.new(local_key().encode(), n.encode(), "sha256").hexdigest()} if n else {}
    return web.Response(text="ok", headers=h)


def make_app() -> web.Application:
    app = web.Application(middlewares=[hardening, auth], client_max_size=8 * 1024 ** 2)
    app.add_routes([
        web.get("/", index), web.post("/login", login), web.get("/tickets", tickets_page),
        web.get("/api/security", security_api), web.post("/api/freeze", freeze_api), web.post("/api/unfreeze", unfreeze_api),
        web.get("/api/telemetry", telemetry_api), web.post("/api/telemetry", telemetry_api),
        web.post(r"/api/approvals/{id}/{verdict:approve|deny}", approval_api),
        web.get("/tickets/{id}/report", ticket_report), web.get("/health", health),
        web.get("/api/devices", devices), web.post("/api/app/show", app_show),
        web.get("/api/resting", resting_api), web.post("/api/wake", wake_api), web.get("/shot/{serial}", shot),
        web.post("/api/action", action), web.post("/api/record/start", record_start),
        web.post("/api/record/stop", record_stop), web.get("/api/flows", flows),
        web.get("/api/flows/{id}", flow_detail), web.post("/api/fleet/up", fleet_up),
        web.post("/api/fleet/down", fleet_down), web.get("/files/{path:.+}", files),
        web.get("/ws/stream/{serial}", stream_ws),
        web.get("/s/{token}", share_page), web.get("/s/{token}/devices", share_devices),
        web.get("/s/{token}/ws/{serial}", share_ws), web.get("/c/{token}", control_link),
        web.get("/api/profiles", profiles_api), web.post("/api/screen", screen_api), web.post("/api/label", label_api),
        web.post("/api/install", install_api),
        web.get("/api/receipts", receipts_api), web.get("/api/watch", watch_api),
        web.get("/api/update", update_status), web.post("/api/update", update_run), web.get("/receipts/{id}.png", receipt_png),
        web.post("/api/printer/test", printer_test_api), web.get("/api/screenshot/{serial}", screenshot_api),
    ])
    return app


_BG: list = []  # background tasks kept alive while the dashboard runs


TICKETS_HTML = """<!doctype html><html><head><meta charset=utf-8><title>Tickets — InfiniteBuild</title>
<meta name=viewport content="width=device-width,initial-scale=1">
<style>body{font:14px/1.5 -apple-system,Segoe UI,Inter,sans-serif;margin:0;background:#f6f7f9;color:#1d1f24}
header{background:#fff;border-bottom:1px solid #e3e5ea;padding:0 20px;height:52px;display:flex;align-items:center;gap:12px}
header a{color:#1d1f24;text-decoration:none}.logo{font-weight:700}main{padding:18px 20px;max-width:1100px}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e3e5ea;border-radius:8px;overflow:hidden}
td,th{padding:9px 12px;border-bottom:1px solid #eef0f3;text-align:left;vertical-align:top}th{font-size:12px;color:#777;font-weight:600}
.s{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600;background:#eef0f3}
.verified,.closed{background:#dff3e7;color:#1a7f4b}.fix.failed,.needs{background:#fde4e2;color:#c4302b}
.reproduced,.gap{background:#fff1d6;color:#8a5a00}.muted{color:#888}a.r{color:#2b62d9}</style></head><body>
<header><a class=logo href="/">InfiniteBuild</a><span class=muted>/</span><b>Tickets</b></header><main>__ROWS__</main>
<script>setTimeout(()=>location.reload(),10000)</script></body></html>"""


async def tickets_page(req):
    import html as _h
    from . import loop
    rows = loop.all_tickets()
    if not rows:
        body = ('<p class=muted>No tickets yet. Ask Claude to fix a bug or build a feature request, or run '
                '<code>infinitebuild ticket open "..."</code>.</p>')
    else:
        trs = []
        for r in rows[:200]:
            try:
                t = loop.get(r["id"])
            except Exception:  # noqa: BLE001
                continue
            last = (t.get("checks") or [{}])[-1]
            rep = (f'<a class=r href="/tickets/{_h.escape(t["id"])}/report">{_h.escape(last.get("verdict", ""))} '
                   f'{_int(last.get("confidence"))}%</a>') if last.get("report") else '<span class=muted>—</span>'
            cls = re.sub(r"[^a-z_-]", "", (str(t["status"]).split() or ["x"])[0].lower()) + (" failed" if "failed" in str(t["status"]) else "")
            trs.append(f"<tr><td><b>{_h.escape(t['id'])}</b><br><span class=muted>{_h.escape(t['kind'])}</span></td>"
                       f"<td>{_h.escape(t['title'])}" + (f"<br><a class=r href='{_h.escape(t['source'])}'>{_h.escape(t['source'])}</a>"
                                                         if str(t.get("source", "")).startswith("http") else "") +
                       f"</td><td><span class='s {cls}'>{_h.escape(t['status'])}</span></td>"
                       f"<td>{_int(t.get('attempts'))}</td><td>{rep}</td></tr>")
        body = ("<table><tr><th>Ticket</th><th>What</th><th>Status</th><th>Attempts</th><th>Last check</th></tr>"
                + "".join(trs) + "</table>")
    return web.Response(text=TICKETS_HTML.replace("__ROWS__", body), content_type="text/html")


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


async def ticket_report(req):
    from . import loop
    try:
        t = loop.get(req.match_info["id"])
    except KeyError:
        raise web.HTTPNotFound()
    checks = t.get("checks") or []
    if not checks:
        raise web.HTTPNotFound(text="no checks yet")
    rep = Path(str(checks[-1].get("report", ""))).resolve()
    root = loop.folder(t["id"]).resolve()
    if rep.name != "report.html" or not rep.is_relative_to(root) or not rep.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(rep)


async def start_dashboard(port: int = 8787, host: str | None = None) -> web.AppRunner:
    from .policy import harden_files
    harden_files()
    host = host or os.environ.get("INFINITEBUILD_HOST", "0.0.0.0" if USERS else "127.0.0.1")  # nosec B104 - wide only with logins
    if host not in ("127.0.0.1", "localhost", "::1") and not USERS:
        raise RuntimeError("the dashboard can control every device: set INFINITEBUILD_USERS=name:password "
                           "before listening on other addresses")
    runner = web.AppRunner(make_app(), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    if os.environ.get("INFINITEBUILD_BT_PRINT", "1") != "0":
        from .pos_hw import watch_bluetooth
        _BG.append(asyncio.create_task(watch_bluetooth()))
    if os.environ.get("INFINITEBUILD_PRINTER", "1") != "0":
        from .printer import PRINTER
        if not PRINTER.ports:
            # emulators reach the Mac's loopback via 10.0.2.2, so localhost is enough (and avoids a firewall
            # prompt); Docker devices come from the bridge network, so they need all interfaces
            local_only = __import__("infinitebuild.plat", fromlist=["x"]).default_backend() == "avd"
            from .plat import docker_bridge_ip
            await PRINTER.start("127.0.0.1" if local_only else (docker_bridge_ip() or "127.0.0.1"))
    return runner


LOGIN_HTML = """<!doctype html><html><head><meta charset=utf-8><title>InfiniteBuild</title>
<meta name=viewport content="width=device-width,initial-scale=1"><style>
body{margin:0;height:100vh;display:grid;place-items:center;background:#07080b;color:#e8eaf0;font:15px/1.4 Inter,system-ui,sans-serif}
form{background:linear-gradient(180deg,#12141a,#0c0d11);border:1px solid #23262f;border-radius:18px;padding:36px;width:300px;box-shadow:0 30px 80px #0008}
h1{margin:0 0 4px;font-size:22px;letter-spacing:-.02em}p{color:#8a8f9c;margin:0 0 22px}
input{width:100%;box-sizing:border-box;margin:6px 0;padding:12px 14px;border-radius:10px;border:1px solid #2a2e38;background:#0a0b0e;color:#fff;font:inherit}
button{width:100%;margin-top:12px;padding:12px;border:0;border-radius:10px;background:#7c5cff;color:#fff;font-weight:600;font:inherit;cursor:pointer}
.err{color:#ff6b81}</style></head><body><form method=post action=/login><h1>InfiniteBuild</h1><p>Sign in to the device fleet</p>
<!--err--><input name=user placeholder=User autofocus><input name=password type=password placeholder=Password><button>Sign in</button></form></body></html>"""

HTML_FILE = Path(__file__).with_name("dashboard.html")  # read on every request: UI edits need only a browser refresh

