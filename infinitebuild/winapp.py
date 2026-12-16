"""InfiniteBuild for Windows: the dashboard in its own window plus a tray icon (next to the clock)
with the same menu as the Mac menu-bar icon. Started from the Start menu or desktop shortcut."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .macapp import DF_HOME, MacApp, load_env

ICON = DF_HOME / "infinitebuild.ico"


def _icon_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), 14, fill=(11, 99, 229, 255))
    d.text((14, 16), "∞", fill="white")
    try:
        from PIL import ImageFont
        f = ImageFont.truetype("seguisym.ttf", 40)
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((2, 2, 62, 62), 14, fill=(11, 99, 229, 255))
        d.text((32, 30), "∞", fill="white", font=f, anchor="mm")
    except Exception:  # noqa: BLE001
        pass
    return img


def make_shortcuts() -> list[str]:
    """Start-menu and desktop shortcuts that open InfiniteBuild without a console window."""
    if sys.platform != "win32":
        return []
    DF_HOME.mkdir(parents=True, exist_ok=True)
    try:
        _icon_image().save(ICON, sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    except Exception:  # noqa: BLE001
        pass
    pyw = Path(sys.executable).with_name("pythonw.exe")
    target = pyw if pyw.exists() else Path(sys.executable)
    places = [Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
              Path(os.environ.get("USERPROFILE", Path.home())) / "Desktop"]
    made = []
    for folder in places:
        if not folder.exists():
            continue
        lnk = folder / "InfiniteBuild.lnk"
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
              "$s.TargetPath='{t}';$s.Arguments='-m infinitebuild.winapp';$s.IconLocation='{ico}';"
              "$s.WorkingDirectory='{home}';$s.Description='InfiniteBuild';$s.Save()").format(
            lnk=str(lnk).replace("'", "''"), t=str(target).replace("'", "''"),
            ico=str(ICON).replace("'", "''"), home=str(Path.home()).replace("'", "''"))
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           capture_output=True, text=True)
        if r.returncode == 0:
            made.append(str(lnk))
    return made


class WinApp(MacApp):
    """Same window and engine as the Mac app; a tray icon instead of the menu bar."""

    def __init__(self):
        super().__init__()
        self.tray = None
        self.update_title = "Check for updates…"

    def show(self):
        try:
            self.window.restore()
        except Exception:  # noqa: BLE001
            pass
        self.window.show()
        self._page_visible(True)

    def _set_update_title(self, title: str):
        self.update_title = title
        if self.tray:
            self.tray.menu = self._menu()
            self.tray.update_menu()

    def _menu(self):
        import pystray
        e = self.engine
        it = pystray.MenuItem
        return pystray.Menu(
            it("Open InfiniteBuild", lambda: self.show(), default=True),
            pystray.Menu.SEPARATOR,
            it("Add a phone", lambda: e.submit(e.add("phone:1"))),
            it("Add a tablet", lambda: e.submit(e.add("tablet:1"))),
            it("Add a kitchen display", lambda: e.submit(e.add("kds:1"))),
            it("Add a POS screen", lambda: e.submit(e.add("pos:1"))),
            pystray.Menu.SEPARATOR,
            it("Stop all devices", lambda: e.submit(e.stop_all())),
            pystray.Menu.SEPARATOR,
            it("Connect to Claude Code…", lambda: self.connect_claude()),
            it(lambda _: self.update_title, lambda: self.check_updates(manual=True)),
            it("Go back to the previous version", lambda: self.update_action("rollback")),
            pystray.Menu.SEPARATOR,
            it("Quit (keep devices running)", lambda: self.quit(stop_devices=False)),
            it("Quit and stop all devices", lambda: self.quit(stop_devices=True)),
        )

    def _after_start(self):
        try:
            import pystray
            self.tray = pystray.Icon("InfiniteBuild", _icon_image(), "InfiniteBuild", self._menu())
            self.tray.run_detached()
        except Exception as e:  # noqa: BLE001
            print("tray icon unavailable:", e, file=sys.stderr)
        self.check_updates()

    def quit(self, stop_devices: bool):
        if self.tray:
            try:
                self.tray.stop()
            except Exception:  # noqa: BLE001
                pass
        super().quit(stop_devices)


def main() -> None:
    load_env()
    try:
        import webview  # noqa: F401
    except ImportError:
        print("pywebview is missing; run the InfiniteBuild installer again", file=sys.stderr)
        sys.exit(1)
    WinApp().run()


if __name__ == "__main__":
    main()
