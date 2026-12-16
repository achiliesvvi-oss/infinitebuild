"""Real phones and tablets plugged in by USB (or paired over Wi-Fi with adb).

They appear on the dashboard with a REAL badge, their model and battery, and you can watch and
control them like any device. Two rules keep someone's hands-on testing safe:

  * "all devices", "my emulator", "phone" and so on never include real devices. Claude uses one only
    when it is named, or with the words "real" / "physical" ("run checkout on my real phone").
  * Settings that would stay changed on a real phone are refused there: screen size, language,
    airplane mode, dark mode, developer switches, network capture and the lean clean-up.
"""
from __future__ import annotations

import asyncio
import re
import time

_CACHE: dict[str, tuple[float, dict]] = {}
TTL = 60.0


class RealDeviceError(RuntimeError):
    pass


def maybe_real(serial: str) -> bool:
    """Cheap pre-check: emulators, Docker devices, iOS simulators and browsers are never real."""
    return not serial.startswith(("emulator-", "127.0.0.1:", "localhost:", "ios-", "web-"))


async def info(dev) -> dict:
    serial = dev.serial
    if not maybe_real(serial):
        return {"real": False}
    hit = _CACHE.get(serial)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    try:
        out = await dev.shell("getprop ro.kernel.qemu; getprop ro.boot.qemu; getprop ro.hardware; "
                              "getprop ro.product.manufacturer; getprop ro.product.model; "
                              "getprop ro.build.version.release; dumpsys battery | grep -m1 level", timeout=8)
    except Exception:  # noqa: BLE001
        return {"real": False}
    lines = (out.splitlines() + [""] * 7)[:7]
    qemu, bqemu, hw, maker, model, release, batt = (x.strip() for x in lines)
    emulated = qemu == "1" or bqemu == "1" or any(k in hw.lower() for k in ("ranchu", "goldfish", "redroid", "cutf", "vsoc"))
    m = re.search(r"(\d+)", batt)
    d = {"real": not emulated}
    if d["real"]:
        name = model if model.lower().startswith(maker.lower()) else f"{maker.title()} {model}".strip()
        d.update(model=name or serial, android=release, battery=int(m.group(1)) if m else None,
                 connection="wifi" if ":" in serial else "usb")
    _CACHE[serial] = (time.time(), d)
    return d


async def real_serials(devs: list) -> set[str]:
    cands = [d for d in devs if maybe_real(d.serial)]
    if not cands:
        return set()
    res = await asyncio.gather(*(info(d) for d in cands))
    return {d.serial for d, r in zip(cands, res) if r.get("real")}


async def guard(dev, what: str) -> None:
    if maybe_real(dev.serial) and (await info(dev)).get("real"):
        raise RealDeviceError(f"{dev.serial} is a real device: {what} would stay changed on it, so InfiniteBuild "
                              "won't do that. Change it by hand on the device, or use an emulator.")
