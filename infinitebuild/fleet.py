"""The fleet = every device adb can see. adb is the single source of truth,
so the CLI, the dashboard and the MCP server all agree without shared state."""
from __future__ import annotations

import asyncio
import re
from typing import Awaitable, Iterable, TypeVar

from .device import ADB, Device, run

T = TypeVar("T")


async def serials(include_paused: bool = False) -> list[str]:
    from .web import WEB_FLEET

    try:
        out = (await run(ADB, "devices", timeout=15)).decode()
    except (OSError, Exception):  # noqa: BLE001  (no adb installed: web-only fleet)
        out = ""
    found = []
    for line in out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) == 2 and parts[1].strip() == "device":
            found.append(parts[0].strip())
    from .backends import paused_serials

    paused = paused_serials()
    if not include_paused:
        found = [s for s in found if s not in paused]   # frozen devices would hang every command
    from .ios import booted_serials
    ios = await booted_serials()
    return sorted(found, key=_natural) + sorted(ios) + sorted(WEB_FLEET.devices, key=_natural)


def _natural(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def select(all_serials: list[str], spec: str | Iterable[str] | None) -> list[str]:
    """spec: "all" | "0-9,15" (indexes into the sorted list) | "emulator-5554,127.0.0.1:5600" |
    a device name set with label_device ("Test warehouse app")."""
    if spec is None or spec == "" or spec == "all":
        return list(all_serials)
    parts = spec.split(",") if isinstance(spec, str) else list(spec)
    chosen: list[str] = []
    for p in (x.strip() for x in parts):
        if not p:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", p)
        if m:
            a = int(m.group(1))
            b = int(m.group(2) or a)
            chosen += all_serials[a : b + 1]
        elif p in all_serials:
            chosen.append(p)
        else:
            from .labels import find
            hits = [x for x in find(p) if x in all_serials]
            if not hits:
                raise ValueError(f"unknown device '{p}' (not a serial, index or device name)")
            chosen += hits
    return list(dict.fromkeys(chosen))


RESPECT_CLAIMS = False


async def devices(spec: str | None = "all", respect_claims: bool | None = None,
                  include_real: bool | None = None, passive: bool = False) -> list:
    """passive=True: just looking (dashboard lists, thumbnails): doesn't count as use, wakes nothing,
    and leaves paused or stopped devices out."""
    from .web import WEB_FLEET

    from .ios import IOSDevice

    every = await serials(include_paused=not passive)
    from .backends import paused_serials
    from .resources import sleeping, wake
    asleep = [] if passive else [s for s in sleeping() if s not in every]
    if asleep:  # stopped for being idle: still yours, booted again when used
        every = every + asleep
    paused = paused_serials()
    if paused and spec in (None, "", "all"):
        from .resources import idle_paused
        mine = paused - idle_paused()   # paused by a person: left out of "all"; idle-paused ones wake up
        every = [s for s in every if s not in mine]
    try:
        chosen = select(every, spec)
    except ValueError:
        # everyday words: "the tablet", "my emulator", "kitchen display", "iPhone"
        from . import easy
        if not isinstance(spec, str) or not easy.understands(spec):
            raise
        try:
            chosen = await easy.match(every, spec)
        except easy.NoneRunning as e:
            if not e.start:
                raise ValueError(f"{e}: plug one in with USB debugging on (or pair it with adb over Wi-Fi)") from None
            raise ValueError(f"{e}. Start one with fleet_up(\"{e.start}\"), or use the test tool, "
                             "which starts it for you") from None
    if RESPECT_CLAIMS if respect_claims is None else respect_claims:  # set by the MCP server: sessions don't take over each other's devices
        from .claims import filter_for
        chosen = filter_for(chosen, explicit=spec not in (None, "", "all"))
    if asleep and set(asleep) & set(chosen):
        woke = await wake([s for s in chosen if s in asleep])
        chosen = [s for s in chosen if s not in asleep or s in woke]
    if paused & set(chosen):  # named a paused (e.g. idle-paused) device: wake it up first
        from .backends import resume_paused
        await resume_paused(chosen)
    from .resources import touch
    for s in chosen if not passive else []:
        touch(s)
    objs = [WEB_FLEET.devices.get(s) or (IOSDevice(s) if s.startswith("ios-") else Device(s)) for s in chosen]
    if passive:
        for o in objs:
            if isinstance(o, Device):
                o.passive = True
    if include_real is not True:
        # real phones someone is testing by hand are used only when named, or with "real"/"physical"
        from .realdev import real_serials
        real = await real_serials(objs)
        if real:
            from .labels import all_labels
            parts = {p.strip().lower() for p in (spec.split(",") if isinstance(spec, str) else (spec or []))}
            labels = all_labels()
            asked = isinstance(spec, str) and any(w in spec.lower() for w in ("real", "physical", "usb"))
            objs = [d for d in objs if d.serial not in real or asked or d.serial.lower() in parts
                    or (labels.get(d.serial, "").lower() in parts and labels.get(d.serial))]
    from .policy import REAL_APPROVED, allowed, load as _pol
    if not allowed("real_devices") or ("real_devices" in _pol()["approve"] and not REAL_APPROVED.get()):
        # policy: real phones are never touched, even when named; or only after a person approves the call
        from .realdev import real_serials
        real = await real_serials(objs)
        objs = [d for d in objs if d.serial not in real]
    try:
        from .telemetry import note_devices
        note_devices(len(objs))
    except Exception:  # noqa: BLE001
        pass
    return objs


def is_ios(dev) -> bool:
    return dev.serial.startswith("ios-")


def is_web(dev) -> bool:
    return dev.serial.startswith("web-")


async def gather_limited(coros: Iterable[Awaitable[T]], limit: int = 25) -> list[T | BaseException]:
    sem = asyncio.Semaphore(limit)

    async def one(c: Awaitable[T]):
        async with sem:
            return await c

    return await asyncio.gather(*(one(c) for c in coros), return_exceptions=True)
