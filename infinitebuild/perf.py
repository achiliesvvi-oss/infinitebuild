"""App speed: cold start time and dropped frames (jank), plus launch options, clipboard and
foldable screens."""
from __future__ import annotations

import asyncio
import json
import re
import shlex


# ------------------------------------------------------------------ start time ---
async def launcher_activity(dev, package: str) -> str:
    out = await dev.shell(f"cmd package resolve-activity --brief {shlex.quote(package)}")
    comps = [ln.strip() for ln in out.splitlines() if "/" in ln]
    if not comps:
        raise RuntimeError(f"{package} is not installed or has no launcher activity")
    return comps[-1]


async def start_time(dev, package: str, runs: int = 3) -> dict:
    """Cold start: the app is stopped, then started and timed by Android (am start -W)."""
    if dev.serial.startswith(("ios-", "web-")):
        raise RuntimeError("start time is measured on Android devices")
    comp = await launcher_activity(dev, package)
    times = []
    for _ in range(max(1, runs)):
        await dev.shell(f"am force-stop {shlex.quote(package)}")
        await asyncio.sleep(0.5)
        out = await dev.shell(f"am start -W -n {shlex.quote(comp)}")
        m = re.search(r"TotalTime:\s*(\d+)", out) or re.search(r"WaitTime:\s*(\d+)", out)
        if m:
            times.append(int(m.group(1)))
        await asyncio.sleep(0.5)
    if not times:
        raise RuntimeError("Android didn't report a start time")
    times.sort()
    return {"device": dev.serial, "package": package, "runs": times, "median_ms": times[len(times) // 2],
            "best_ms": times[0], "worst_ms": times[-1]}


# ----------------------------------------------------------------------- jank ---
async def reset_frames(dev, package: str) -> None:
    await dev.shell(f"dumpsys gfxinfo {shlex.quote(package)} reset >/dev/null")


async def frames(dev, package: str) -> dict:
    out = await dev.shell(f"dumpsys gfxinfo {shlex.quote(package)}")

    def num(pat, default=0.0):
        m = re.search(pat, out)
        return float(m.group(1)) if m else default
    total = int(num(r"Total frames rendered:\s*(\d+)"))
    janky = int(num(r"Janky frames:\s*(\d+)"))
    return {"device": dev.serial, "frames": total, "janky": janky,
            "janky_percent": round(100 * janky / total, 1) if total else 0.0,
            "p50_ms": num(r"50th percentile:\s*(\d+)ms"), "p90_ms": num(r"90th percentile:\s*(\d+)ms"),
            "p95_ms": num(r"95th percentile:\s*(\d+)ms"), "p99_ms": num(r"99th percentile:\s*(\d+)ms"),
            "slow_ui_thread": int(num(r"Number Slow UI thread:\s*(\d+)")),
            "slow_bitmap_uploads": int(num(r"Number Slow bitmap uploads:\s*(\d+)"))}


def format_frames(f: dict) -> str:
    if not f["frames"]:
        return f"{f['device']}: no frames drawn (did the app draw anything since the reset?)"
    verdict = "smooth" if f["janky_percent"] < 5 else "some stutter" if f["janky_percent"] < 15 else "janky"
    return (f"{f['device']}: {f['frames']} frames, {f['janky']} janky ({f['janky_percent']}%, {verdict}); "
            f"frame time p50 {f['p50_ms']:.0f}ms, p90 {f['p90_ms']:.0f}ms, p99 {f['p99_ms']:.0f}ms"
            + (f"; {f['slow_ui_thread']} slow UI-thread frames" if f["slow_ui_thread"] else ""))


# ------------------------------------------------------------ launch options ---
async def launch_with(dev, package: str, locale: str = "", args: dict | None = None) -> str:
    """Start an app in a chosen language and/or with launch arguments.
    Android: per-app language (Android 13+) and intent string extras. iOS: -AppleLanguages and
    launch arguments. Web: query parameters on the URL."""
    args = args or {}
    if dev.serial.startswith("ios-"):
        from .ios import simctl
        cmd = ["launch", "--terminate-running-process", dev.udid, package]
        if locale:
            lang = locale.split("-")[0]
            cmd += ["-AppleLanguages", f"({lang})", "-AppleLocale", locale.replace("-", "_")]
        for k, v in args.items():
            cmd += [f"-{k}", str(v)]
        await simctl(*cmd)
        return f"launched {package} on {dev.serial}" + (f" in {locale}" if locale else "")
    if dev.serial.startswith("web-"):
        from urllib.parse import urlencode
        url = package + (("&" if "?" in package else "?") + urlencode(args) if args else "")
        if locale:
            await dev.set_locale(locale) if hasattr(dev, "set_locale") else None
        await dev.launch(url)
        return f"opened {url} on {dev.serial}"
    q = shlex.quote(package)
    if locale:
        out = await dev.shell(f"cmd locale set-app-locales {q} --locales {shlex.quote(locale)} 2>&1")
        if "Unknown command" in out or "Error" in out:
            raise RuntimeError("per-app language needs Android 13+; use set_locale to change the whole device")
    if args:
        comp = await launcher_activity(dev, package)
        extras = " ".join(f"--es {shlex.quote(str(k))} {shlex.quote(str(v))}" for k, v in args.items())
        await dev.shell(f"am force-stop {q}; am start -n {shlex.quote(comp)} {extras}")
    else:
        await dev.shell(f"am force-stop {q}")
        await dev.launch(package)
    return f"launched {package} on {dev.serial}" + (f" in {locale}" if locale else "") + (f" with {json.dumps(args)}" if args else "")


# ------------------------------------------------------------------ clipboard ---
async def clipboard_set(dev, text: str) -> str:
    if dev.serial.startswith("ios-"):
        proc = await asyncio.create_subprocess_exec("xcrun", "simctl", "pbcopy", dev.udid, stdin=asyncio.subprocess.PIPE)
        await proc.communicate(text.encode())
        return "copied to the simulator's clipboard"
    if dev.serial.startswith("web-"):
        await dev.page.evaluate("t => navigator.clipboard.writeText(t)", text)
        return "copied to the browser's clipboard"
    raise RuntimeError("Android doesn't let tools write the clipboard; type the text with type_text instead")


async def clipboard_get(dev) -> str:
    if dev.serial.startswith("ios-"):
        proc = await asyncio.create_subprocess_exec("xcrun", "simctl", "pbpaste", dev.udid, stdout=asyncio.subprocess.PIPE)
        out, _ = await proc.communicate()
        return out.decode(errors="replace")
    if dev.serial.startswith("web-"):
        return await dev.page.evaluate("() => navigator.clipboard.readText()")
    raise RuntimeError("Android doesn't let tools read the clipboard")


# ------------------------------------------------------------------- foldable ---
FOLD = {"closed": "fold-closed", "open": "fold-open"}


async def fold(dev, open_: bool) -> str:
    """Pixel Fold-style screens: closed = the narrow outer screen, open = the big inner one."""
    if dev.serial.startswith(("ios-", "web-")):
        raise RuntimeError("folding works on Android devices")
    from .profiles import ANDROID
    prof = FOLD["open" if open_ else "closed"]
    w, h, dpi = ANDROID[prof]
    await dev.set_screen(w, h, dpi)
    return f"{dev.serial} {'unfolded' if open_ else 'folded'} ({prof})"
