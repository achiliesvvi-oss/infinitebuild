"""InfiniteBuild for Mac: a real app instead of Terminal + a browser tab.

* Dock icon and its own window showing the dashboard (native WebKit view)
* Menu-bar icon: open the dashboard, add a phone / tablet / KDS / iPhone, stop devices, quit
* On launch it starts the dashboard and, if no devices are running, your usual set of
  devices (config: autostart, default "phone:2"; only as many as fit in memory). Closing the window minimizes it to the
  Dock (InfiniteBuild keeps running); the menu-bar icon has Quit with or without stopping devices.

Built by scripts/build_mac_app.sh into ~/Applications/InfiniteBuild.app.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import socket
import sys
import threading
from pathlib import Path

DF_HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
PORT = int(os.environ.get("INFINITEBUILD_PORT", 8787))
URL = f"http://localhost:{PORT}/"


def _open_url(**query) -> str:
    if os.environ.get("INFINITEBUILD_USERS"):
        return URL
    from .dashboard import local_url
    return local_url(PORT, **query)


def _starting_html(url: str) -> str:
    """Shown until the dashboard answers: the window used to load the address before the server
    was up, and WebView2 (Windows) then stayed blank for good."""
    return ("<!doctype html><meta charset=utf-8><body style='margin:0;background:#f6f7f9;font:15px system-ui;"
            "color:#555;display:grid;place-items:center;height:100vh'><div>Starting InfiniteBuild…</div><script>"
            f"const U={json.dumps(url)},H={json.dumps(f'http://127.0.0.1:{PORT}/health')};"
            "(async function wait(){try{await fetch(H,{mode:'no-cors',cache:'no-store'});location.replace(U)}"
            "catch(e){setTimeout(wait,500)}})()</script>")


def load_env() -> None:
    """Paths saved by start_mac.sh (Android SDK, adb, Java), since apps opened from
    Finder don't inherit the Terminal's environment."""
    try:
        env = json.loads((DF_HOME / "env.json").read_text())
    except (OSError, ValueError):
        env = {}
    prepend = env.pop("PATH_PREPEND", [])
    for k, v in env.items():
        os.environ.setdefault(k, v)
    os.environ["PATH"] = os.pathsep.join([*prepend, "/opt/homebrew/bin", "/usr/local/bin", os.environ.get("PATH", "")])


def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def ours_on_port(port: int) -> bool:
    """Is the dashboard on this port really ours? It must answer a fresh nonce with our key's HMAC."""
    import hmac as _h
    import secrets as _s
    import urllib.request
    from .dashboard import local_key
    n = _s.token_hex(16)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health?nonce={n}", timeout=3) as r:  # nosec B310
            proof = r.headers.get("X-IB-Proof", "")
    except OSError:
        return False
    return _h.compare_digest(proof, _h.new(local_key().encode(), n.encode(), "sha256").hexdigest())


class Engine:
    """Runs the dashboard and device operations on a background asyncio loop."""

    def __init__(self, on_message=lambda m: None):
        self.loop = asyncio.new_event_loop()
        self.on_message = on_message
        self.thread = threading.Thread(target=self._run, daemon=True, name="infinitebuild-engine")

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def start(self) -> None:
        self.thread.start()
        self.submit(self._boot())

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    async def _boot(self) -> None:
        if not port_in_use(PORT):
            from .dashboard import start_dashboard
            await start_dashboard(PORT, "127.0.0.1")
        elif not await asyncio.to_thread(ours_on_port, PORT):
            self.on_message(f"Something else is using port {PORT}, so InfiniteBuild won't open it. "
                            "Quit that program or set INFINITEBUILD_PORT.")
            raise RuntimeError(f"port {PORT} is taken by another program")
        from .images import load_config
        mix = load_config().get("autostart", "phone:2")
        if mix and await self.running_count() == 0:
            self.on_message(f"Starting your devices ({mix.replace(',', ', ')})… first boot can take a minute")
            r = await self.add(mix, quiet=True)
            self.on_message("Not all devices fit in memory: " + r.split("this computer has", 1)[1].split(".")[0]
                            if "this computer has" in (r or "") else "Devices ready")
        asyncio.get_running_loop().create_task(self._idle_pauser())

    async def _idle_pauser(self) -> None:
        """Every minute: pause emulators nobody has used for a while (0% CPU); using one wakes it."""
        from .resources import pause_idle, stop_idle
        seen: dict[str, float] = {}
        while True:
            await asyncio.sleep(60)
            try:
                await stop_idle(seen, log=self.on_message)   # long idle: stop (frees memory)
                await pause_idle(seen, log=self.on_message)  # short idle: pause (frees CPU)
            except Exception:  # noqa: BLE001 - never let the pauser take the app down
                pass

    async def running_count(self) -> int:
        from . import fleet
        try:
            return len(await fleet.serials())
        except Exception:  # noqa: BLE001
            return 0

    async def add(self, mix: str, quiet: bool = False) -> str:
        from .mcp_server import fleet_up
        if not quiet:
            self.on_message(f"Adding {mix}…")
        try:
            r = await fleet_up(mix)
        except Exception as e:  # noqa: BLE001
            r = f"Couldn't start {mix}: {e}"
        self.on_message(r.replace("\n", " · "))
        return r

    async def stop_all(self) -> str:
        from .mcp_server import fleet_down
        r = await fleet_down()
        self.on_message(r)
        return r


class StatusItem:
    """Menu-bar icon (PyObjC). Created on the main thread."""

    def __init__(self, app: "MacApp"):
        from AppKit import NSMenu, NSMenuItem, NSStatusBar, NSVariableStatusItemLength, NSImage
        from Foundation import NSObject
        import objc

        outer = app

        class Target(NSObject):
            def open_(self, sender): outer.show()
            def addPhone_(self, sender): outer.engine.submit(outer.engine.add("phone:1"))
            def addTablet_(self, sender): outer.engine.submit(outer.engine.add("tablet:1"))
            def addKds_(self, sender): outer.engine.submit(outer.engine.add("kds:1"))
            def addPos_(self, sender): outer.engine.submit(outer.engine.add("pos:1"))
            def addIphone_(self, sender): outer.engine.submit(outer.engine.add("ios-iphone:1"))
            def stopAll_(self, sender): outer.engine.submit(outer.engine.stop_all())
            def quitKeep_(self, sender): outer.quit(stop_devices=False)
            def quitStop_(self, sender): outer.quit(stop_devices=True)
            def checkUpdates_(self, sender): outer.check_updates(manual=True)
            def rollback_(self, sender): outer.update_action("rollback")
            def connectClaude_(self, sender): outer.connect_claude()

        self.target = Target.alloc().init()
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        img = None
        try:
            img = NSImage.imageWithSystemSymbolName_accessibilityDescription_("iphone.gen3.radiowaves.left.and.right", "InfiniteBuild")
        except Exception:  # noqa: BLE001
            pass
        if img:
            img.setTemplate_(True)
            self.item.button().setImage_(img)
        else:
            self.item.button().setTitle_("IB")
        menu = NSMenu.alloc().init()

        def add(title, sel, key=""):
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, sel, key)
            mi.setTarget_(self.target)
            menu.addItem_(mi)

        add("Open InfiniteBuild", "open:", "o")
        menu.addItem_(NSMenuItem.separatorItem())
        add("Add a phone", "addPhone:")
        add("Add a tablet", "addTablet:")
        add("Add a kitchen display", "addKds:")
        add("Add a POS screen", "addPos:")
        add("Add an iPhone (needs Xcode)", "addIphone:")
        menu.addItem_(NSMenuItem.separatorItem())
        add("Stop all devices", "stopAll:")
        menu.addItem_(NSMenuItem.separatorItem())
        add("Connect to Claude Code…", "connectClaude:")
        self.update_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Check for updates…", "checkUpdates:", "")
        self.update_item.setTarget_(self.target)
        menu.addItem_(self.update_item)
        add("Go back to the previous version", "rollback:")
        menu.addItem_(NSMenuItem.separatorItem())
        add("Quit (keep devices running)", "quitKeep:", "q")
        add("Quit and stop all devices", "quitStop:")
        self.item.setMenu_(menu)
        objc  # keep import referenced


class MacApp:
    def __init__(self):
        import webview
        self.webview = webview
        self.quitting = False
        self.engine = Engine(on_message=self.notify)
        self.window = webview.create_window(
            "InfiniteBuild", html=_starting_html(_open_url()), width=1500, height=950, min_size=(900, 600),
            background_color="#f6f7f9", text_select=True)
        from . import dashboard
        dashboard.APP_HOOK["show"] = self.show_device  # "open my devices" from Claude/CLI: this window, no new tab
        self.window.events.closing += self._on_closing
        # minimized = nobody looking: the page stops live video and polling (0 load) until restored
        for name, visible in (("minimized", False), ("restored", True), ("shown", True), ("maximized", True)):
            ev = getattr(self.window.events, name, None)
            if ev is not None:
                ev += (lambda v: (lambda *a: self._page_visible(v)))(visible)
        self.status = None

    # ---- window ------------------------------------------------------------
    def _on_closing(self):
        if self.quitting:
            return True
        self._page_visible(False)
        self.window.minimize()  # closing keeps InfiniteBuild running; click the Dock icon to bring it back
        return False

    def show(self):
        self.window.show()
        self._page_visible(True)
        try:
            from AppKit import NSApp
            NSApp.activateIgnoringOtherApps_(True)
        except Exception:  # noqa: BLE001
            pass

    def _page_visible(self, visible: bool) -> None:
        try:
            self.window.evaluate_js(f"typeof ibSetVisible=='function'&&ibSetVisible({'true' if visible else 'false'})")
        except Exception:  # noqa: BLE001
            pass

    def show_device(self, device: str = "", view: str = "") -> None:
        try:
            self.window.load_url(_open_url(device=device, view=view))
        except Exception:  # noqa: BLE001
            pass
        self.show()

    def notify(self, message: str):
        js = "typeof toast=='function'&&toast(" + json.dumps(message) + ")"
        try:
            self.window.evaluate_js(js)
        except Exception:  # noqa: BLE001
            pass

    def quit(self, stop_devices: bool):
        if stop_devices:
            try:
                self.engine.submit(self.engine.stop_all()).result(timeout=120)
            except Exception:  # noqa: BLE001
                pass
        self.quitting = True
        try:
            self.window.destroy()
        finally:
            os._exit(0)

    # ---- updates & Claude ----------------------------------------------------
    def check_updates(self, manual: bool = False):
        """Background check on launch (cached a day); 'Check for updates' forces it and installs."""
        import threading
        from . import updater

        def work():
            st = updater.check(force=manual)
            if st.get("available"):
                self._set_update_title(f"Update to {st['latest']}…")
                if manual:
                    self.update_action("apply")
                else:
                    self.notify(f"⬆ InfiniteBuild {st['latest']} is available: menu bar > Update")
            elif manual:
                self.notify(st["message"] if st.get("configured") else "Updates aren't set up for this copy")
        threading.Thread(target=work, daemon=True).start()

    def _set_update_title(self, title: str):
        try:
            from PyObjCTools import AppHelper
            AppHelper.callAfter(lambda: self.status.update_item.setTitle_(title))
        except Exception:  # noqa: BLE001
            pass

    def update_action(self, what: str):
        """Install the update (or go back), then restart the app. Devices keep running."""
        import subprocess
        import threading
        from . import updater

        def work():
            try:
                self.notify("Updating InfiniteBuild…" if what == "apply" else "Going back to the previous version…")
                r = updater.apply(log=self.notify) if what == "apply" else updater.rollback(log=self.notify)
                self.notify(f"InfiniteBuild {r['to']} installed; restarting (your devices keep running)")
                time.sleep(1.5)
                from .plat import detached
                subprocess.Popen(updater.restart_command(), stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, **detached())
                self.quit(stop_devices=False)
            except Exception as e:  # noqa: BLE001
                self.notify(f"Update didn't run: {e}")
        threading.Thread(target=work, daemon=True).start()

    def connect_claude(self):
        import threading
        from . import claude_code

        def work():
            try:
                self.notify(claude_code.connect(approve="none").splitlines()[0])
            except Exception as e:  # noqa: BLE001
                self.notify(f"Couldn't connect to Claude Code: {e}")
        threading.Thread(target=work, daemon=True).start()

    # ---- startup -------------------------------------------------------------
    def _after_start(self):
        """Runs once the native window exists (pywebview calls it on a worker thread)."""
        try:
            from PyObjCTools import AppHelper
            AppHelper.callAfter(self._make_status_item)
        except Exception:  # noqa: BLE001
            pass
        self.check_updates()

    def _make_status_item(self):
        try:
            self.status = StatusItem(self)
        except Exception as e:  # noqa: BLE001
            print("menu-bar icon unavailable:", e, file=sys.stderr)

    def run(self):
        self.engine.start()
        menu = None
        try:
            from webview.menu import Menu, MenuAction, MenuSeparator
            e = self.engine
            menu = [Menu("Devices", [
                MenuAction("Add a phone", lambda: e.submit(e.add("phone:1"))),
                MenuAction("Add a tablet", lambda: e.submit(e.add("tablet:1"))),
                MenuAction("Add a kitchen display", lambda: e.submit(e.add("kds:1"))),
                MenuAction("Add a POS screen", lambda: e.submit(e.add("pos:1"))),
                *([MenuAction("Add an iPhone", lambda: e.submit(e.add("ios-iphone:1")))] if sys.platform == "darwin" else []),
                MenuSeparator(),
                MenuAction("Stop all devices", lambda: e.submit(e.stop_all())),
            ])]
        except Exception:  # noqa: BLE001
            pass
        # wait (briefly) for the dashboard so the window doesn't open on an error page
        for _ in range(50):
            if port_in_use(PORT):
                break
            import time
            time.sleep(0.1)
        kwargs = {"menu": menu} if menu else {}
        DF_HOME.mkdir(parents=True, exist_ok=True)
        self.webview.start(self._after_start, gui="cocoa" if sys.platform == "darwin" else ("edgechromium" if sys.platform == "win32" else None),
                           private_mode=False, storage_path=str(DF_HOME / "webview"),  # remember tile sizes etc.
                           **kwargs)


def main() -> None:
    load_env()
    try:
        import webview  # noqa: F401
    except ImportError:
        print("pywebview is missing: run  ~/.infinitebuild-venv/bin/pip install 'pywebview>=5'", file=sys.stderr)
        sys.exit(1)
    MacApp().run()


if __name__ == "__main__":
    main()
