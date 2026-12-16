"""Web devices: headless Chromium pages that behave like fleet devices.

A WebDevice exposes the same methods the test runner and MCP tools use on
Android devices (screenshot, tap, type_text, wait_for, crashes...), so one YAML
test style works for both. API calls are recorded into the same flow log, and
network conditions + mocks from network.py apply to them too."""
from __future__ import annotations

import asyncio
import json
import re
import time

from .device import AdbError, Element
from .mitm_addon import CONDITIONS, FLOWS, MOCKS, NET_DIR, _Watched
from .profiles import WEB

_KEYS = {"ENTER": "Enter", "BACK": "Alt+ArrowLeft", "TAB": "Tab", "DEL": "Backspace",
         "BACKSPACE": "Backspace", "ESCAPE": "Escape", "UP": "ArrowUp", "DOWN": "ArrowDown",
         "LEFT": "ArrowLeft", "RIGHT": "ArrowRight", "HOME": "Home", "SPACE": " "}

_CDP_NET = {  # preset -> (latency ms, download kbps, upload kbps)
    "wifi": (20, 30000, 15000), "4g": (60, 9000, 4000), "3g": (250, 750, 250),
    "slow3g": (600, 300, 120), "edge": (900, 120, 60), "flaky": (300, 2000, 800),
}



def check_url(url: str) -> None:
    """Web devices only open web pages: file:// and other schemes would let a caller read this computer's files."""
    from urllib.parse import urlsplit
    if str(url).strip().lower() in ("about:blank", ""):
        return
    if urlsplit(str(url)).scheme.lower() not in ("http", "https"):
        raise ValueError(f"web devices only open http(s) pages, not {str(url)[:40]!r}")


def _ignore_tls() -> bool:
    """Certificate errors are refused unless you opt in (staging hosts with private certificates)."""
    import os
    return os.environ.get("INFINITEBUILD_WEB_IGNORE_TLS") == "1"


def _in_container() -> bool:
    import os
    # root can't use Chromium's sandbox at all; in a container the container is the sandbox
    return (os.path.exists("/.dockerenv") or os.environ.get("INFINITEBUILD_IN_DOCKER") == "1"
            or (hasattr(os, "geteuid") and os.geteuid() == 0))

class WebDevice:
    def __init__(self, serial: str, page, context, profile: str, start_url: str | None):
        self.serial, self.page, self.context = serial, page, context
        self.profile, self.start_url = profile, start_url
        self.console_errors: list[str] = []
        self._n = 0
        self._mocks = _Watched(MOCKS, [])
        self._cond = _Watched(CONDITIONS, {})
        self._applied_cond: str | None = None
        page.on("console", lambda m: m.type == "error" and self.console_errors.append(f"console: {m.text}"))
        page.on("pageerror", lambda e: self.console_errors.append(f"page error: {e}"))
        page.on("requestfinished", lambda r: asyncio.ensure_future(self._record(r)))
        page.on("requestfailed", lambda r: asyncio.ensure_future(self._record(r, r.failure)))

    def __repr__(self) -> str:
        return f"WebDevice({self.serial}, {self.profile})"

    # ---- API capture ------------------------------------------------------
    async def _record(self, req, failure: str | None = None) -> None:
        try:
            await self._record_one(req, failure)
        except Exception:  # noqa: BLE001 - the page closed while a request was finishing
            pass

    async def _record_one(self, req, failure: str | None = None) -> None:
        if req.resource_type not in ("xhr", "fetch", "document", "websocket", "eventsource", "other"):
            return
        resp = None if failure else await req.response()
        body = None
        if resp is not None:
            ctype = (resp.headers.get("content-type") or "").lower()
            if any(t in ctype for t in ("json", "text", "xml", "javascript", "graphql")):
                try:
                    body = (await resp.text())[:65536]
                except Exception:  # noqa: BLE001
                    body = None
        t = req.timing or {}
        ms = round(t.get("responseEnd", 0) - t.get("requestStart", 0), 1) if t.get("responseEnd", -1) > 0 else 0
        url = req.url
        self._n += 1
        rec = {
            "id": f"{int(time.time() * 1000)}-w{self._n}", "device": self.serial, "ts": time.time() - ms / 1000,
            "ms": ms, "method": req.method, "url": url,
            "host": re.sub(r"^https?://([^/:]+).*", r"\1", url),
            "path": re.sub(r"^https?://[^/]+", "", url).split("?")[0] or "/",
            "status": resp.status if resp else None, "error": failure,
            "req_headers": await req.all_headers(), "req_body": (req.post_data or None),
            "resp_headers": await resp.all_headers() if resp else {}, "resp_body": body,
            "resp_size": 0, "mock": None,
        }
        NET_DIR.mkdir(parents=True, exist_ok=True)
        with open(FLOWS, "a") as f:
            f.write(json.dumps(rec) + "\n")

    async def _route(self, route) -> None:
        url, method = route.request.url, route.request.method
        from . import posthog as PH
        k = PH.kind(url) if method == "POST" else None
        if k == "capture":
            try:
                events = PH.parse(url, await route.request.all_headers(), route.request.post_data_buffer)
            except Exception:  # noqa: BLE001
                events = []
            held = PH.mode() == "hold"
            PH.record(self.serial, url, events, held)
            if held:
                status, body = PH.held_answer(url, events)
                await route.fulfill(status=status, body=json.dumps(body), headers={
                    "content-type": "application/json", "access-control-allow-origin": "*"})
                return
        elif k == "flags":
            over = PH.flag_overrides(self.serial)
            if over:
                try:
                    resp = await route.fetch()
                    body = await resp.body()
                except Exception:  # noqa: BLE001 - PostHog unreachable: answer with just the forced flags
                    body = b"{}"
                await route.fulfill(status=200, body=PH.patch_flags(body, over),
                                    headers={"content-type": "application/json", "access-control-allow-origin": "*"})
                return
        for m in self._mocks.get():
            if m.get("device", "all") not in ("all", self.serial):
                continue
            if m.get("method") and m["method"].upper() != method:
                continue
            if re.search(m["match"], url):
                if m.get("delay_ms"):
                    await asyncio.sleep(m["delay_ms"] / 1000)
                body = m.get("body", "")
                await route.fulfill(status=int(m.get("status", 200)),
                                    body=body if isinstance(body, str) else json.dumps(body),
                                    headers={"content-type": "application/json", **(m.get("headers") or {})})
                return
        await route.continue_()

    async def _cond_loop(self) -> None:
        # applied outside request handling (doing it inside a route handler deadlocks)
        while not self.page.is_closed():
            try:
                await self._apply_conditions()
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(1)

    async def _apply_conditions(self) -> None:
        conds = self._cond.get()
        c = conds.get(self.serial) or conds.get("all") or {}
        key = json.dumps(c, sort_keys=True)
        if key == self._applied_cond:
            return
        self._applied_cond = key
        await self.context.set_offline(bool(c.get("offline")))
        if not hasattr(self, "_cdp"):
            self._cdp = await self.context.new_cdp_session(self.page)
        cdp = self._cdp
        kbps = float(c.get("kbps") or 0)
        await cdp.send("Network.emulateNetworkConditions", {
            "offline": bool(c.get("offline")), "latency": float(c.get("latency_ms") or 0),
            "downloadThroughput": kbps * 125 if kbps else -1,
            "uploadThroughput": kbps * 62 if kbps else -1,
        })

    # ---- device-like interface -------------------------------------------
    async def booted(self) -> bool:
        return not self.page.is_closed()

    async def info(self) -> dict:
        return {"serial": self.serial, "model": f"Chromium {self.profile}", "android": "web",
                "booted": await self.booted()}

    async def size(self) -> tuple[int, int]:
        vp = self.page.viewport_size or {"width": 1280, "height": 800}
        return vp["width"], vp["height"]

    async def screenshot(self) -> bytes:
        return await self.page.screenshot(type="png")

    async def frame(self):
        import io as _io
        from PIL import Image
        return Image.open(_io.BytesIO(await self.screenshot()))

    async def screenshot_jpeg(self, max_side: int = 900, quality: int = 72) -> tuple[bytes, float]:
        from .imaging import to_jpeg
        return to_jpeg(await self.page.screenshot(type="jpeg", quality=90), max_side, quality)

    async def goto(self, url: str) -> None:
        check_url(url)
        await self.page.goto(url, wait_until="domcontentloaded", timeout=45000)

    async def launch(self, url: str | None = None) -> None:
        target = url if url and "://" in url else self.start_url
        if target:
            check_url(target)
        if not target:
            raise AdbError("web device has no URL: pass `url:` in the test or a launch target")
        await self.goto(target)

    async def tap(self, x: float, y: float) -> None:
        await self.page.mouse.click(x, y)

    async def long_press(self, x: float, y: float, ms: int = 800) -> None:
        await self.page.mouse.move(x, y)
        await self.page.mouse.down()
        await asyncio.sleep(ms / 1000)
        await self.page.mouse.up()

    async def swipe(self, x1, y1, x2, y2, ms: int = 300) -> None:
        await self.page.mouse.move(x1, y1)
        await self.page.mouse.wheel(x1 - x2, y1 - y2)

    async def type_text(self, text: str) -> None:
        await self.page.keyboard.type(text, delay=10)

    async def key(self, key) -> None:
        k = str(key).upper()
        if k == "BACK":
            await self.page.go_back()
        else:
            await self.page.keyboard.press(_KEYS.get(k, str(key)))

    async def shell(self, js: str, timeout: float = 60) -> str:
        """For web devices 'shell' evaluates JavaScript in the page."""
        return json.dumps(await self.page.evaluate(js), default=str)[:8000]

    async def find(self, text=None, id=None, desc=None, exact=False) -> list[Element]:
        if id is not None:
            loc = self.page.locator(id)               # CSS selector
        elif desc is not None:
            loc = self.page.get_by_label(desc, exact=exact)
        elif text is not None:
            loc = self.page.get_by_text(text, exact=exact)
        else:
            return []
        out = []
        for i in range(min(await loc.count(), 20)):
            item = loc.nth(i)
            if not await item.is_visible():
                continue
            box = await item.bounding_box()
            if not box:
                continue
            label = (await item.inner_text())[:80] if text is not None else ""
            out.append(Element(label, desc or "", id or "", "web", True,
                               (int(box["x"]), int(box["y"]), int(box["x"] + box["width"]),
                                int(box["y"] + box["height"]))))
        return out

    async def ui_elements(self) -> list[Element]:
        items = await self.page.evaluate("""() => [...document.querySelectorAll(
            'a,button,input,select,textarea,[role=button],[onclick],h1,h2,h3,label')]
            .filter(e => e.offsetParent !== null).slice(0, 300).map(e => {
              const r = e.getBoundingClientRect();
              return {t: (e.innerText || e.value || e.placeholder || '').trim().slice(0, 60),
                      d: e.getAttribute('aria-label') || '', id: e.id ? '#' + e.id : '',
                      c: e.tagName.toLowerCase(), k: !/^H\\d|LABEL$/.test(e.tagName),
                      b: [r.left, r.top, r.right, r.bottom].map(Math.round)}})""")
        return [Element(i["t"], i["d"], i["id"], i["c"], i["k"], tuple(i["b"])) for i in items
                if i["b"][2] > i["b"][0] and i["b"][3] > i["b"][1]]

    async def tap_element(self, **q) -> Element:
        hits = await self.find(**q)
        if not hits:
            raise AdbError(f"no element matching {q}")
        await self.tap(*hits[0].center)
        return hits[0]

    async def wait_for(self, timeout: float = 15, **q) -> Element:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            hits = await self.find(**q)
            if hits:
                return hits[0]
            await asyncio.sleep(0.3)
        raise AdbError(f"timed out after {timeout:.0f}s waiting for {q}")

    async def clear_logs(self) -> None:
        self.console_errors.clear()

    async def crashes(self, package=None) -> list[str]:
        return [e for e in self.console_errors if e.startswith("page error")]

    async def logs(self, package=None, lines: int = 200, level: str = "V") -> str:
        return "\n".join(self.console_errors[-lines:]) or "(no console errors)"

    async def stop_app(self, package=None) -> None:
        await self.page.goto("about:blank")

    async def clear_app(self, package=None) -> None:
        await self.context.clear_cookies()
        await self.page.evaluate("() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }")

    async def install(self, apk: str) -> None:
        raise AdbError("web devices cannot install APKs")

    async def scan(self, code: str, mode: str = "keyboard") -> None:
        await self.type_text(code)
        await self.key("ENTER")

    async def set_network(self, online: bool) -> None:
        await self.context.set_offline(not online)

    async def set_appearance(self, dark: bool) -> None:
        await self.page.emulate_media(color_scheme="dark" if dark else "light")

    async def set_location(self, lat: float, lng: float) -> None:
        await self.context.grant_permissions(["geolocation"])
        await self.context.set_geolocation({"latitude": lat, "longitude": lng})


class WebFleet:
    """Owns the browser. Web devices live inside the process that started them
    (the MCP server, which also hosts the dashboard)."""

    def __init__(self):
        self._pw = None
        self.browser = None
        self.devices: dict[str, WebDevice] = {}

    async def _ensure(self):
        if self.browser is None:
            from playwright.async_api import async_playwright
            self._pw = await async_playwright().start()
            import os
            # No DevTools port unless asked for: any local process, including an app inside an emulator
            # (10.0.2.2), could drive an open one with no password.
            port = os.environ.get("INFINITEBUILD_DEVTOOLS_PORT", "")
            self.devtools_port = int(port) if port.isdigit() else None
            args = ["--disable-dev-shm-usage"] + ([f"--remote-debugging-port={self.devtools_port}"]
                                                  if self.devtools_port else [])
            try:
                # keep Chromium's sandbox: pages under test are untrusted
                self.browser = await self._pw.chromium.launch(headless=True, args=args, chromium_sandbox=True)
            except Exception as e:  # noqa: BLE001 - e.g. a root container with no user namespaces
                if os.environ.get("INFINITEBUILD_WEB_NO_SANDBOX") != "1" and not _in_container():
                    raise RuntimeError("Chromium's sandbox could not start. In a container that is the sandbox, "
                                       "set INFINITEBUILD_WEB_NO_SANDBOX=1.") from e
                self.browser = await self._pw.chromium.launch(headless=True, args=args + ["--no-sandbox"])

    async def up(self, count: int, profile: str = "desktop", url: str | None = None) -> list[str]:
        await self._ensure()
        if profile not in WEB:
            raise ValueError(f"unknown web profile '{profile}': {', '.join(WEB)}")
        made = []
        start = max([int(s.split("-")[1]) for s in self.devices] + [-1]) + 1
        for i in range(start, start + count):
            ctx = await self.browser.new_context(**WEB[profile], ignore_https_errors=_ignore_tls())
            page = await ctx.new_page()
            dev = WebDevice(f"web-{i}", page, ctx, profile, url)
            await ctx.route("**/*", dev._route)
            dev._task = asyncio.create_task(dev._cond_loop())
            self.devices[dev.serial] = dev
            made.append(dev.serial)
        if url:
            await asyncio.gather(*(self.devices[s].goto(url) for s in made), return_exceptions=True)
        return made

    async def down(self) -> int:
        n = len(self.devices)
        for d in self.devices.values():
            await d.context.close()
        self.devices.clear()
        if self.browser:
            await self.browser.close()
            await self._pw.stop()
            self.browser = self._pw = None
        return n


WEB_FLEET = WebFleet()
