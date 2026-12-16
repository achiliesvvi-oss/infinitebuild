"""Restaurant hardware the emulators don't have: contactless card taps and Bluetooth receipt
printers.

Emulators have no NFC chip and no Bluetooth printer, so both work through a small hook in your
app's DEBUG build (snippets in docs/POS_HARDWARE.md):

  * Card taps: InfiniteBuild sends the tap to the app (an Android broadcast, an iOS deep link or a
    browser event) with a test card, amount and outcome. If the app talks to a payment provider,
    payment_outcome makes the provider's API answer the same way.
  * Bluetooth printers: the debug build logs the ESC/POS bytes it would send over Bluetooth
    (tag InfiniteBuildPrint). InfiniteBuild collects them and shows the receipt exactly like the
    network printer does. Or point debug builds at the network printer (10.0.2.2:9100).
"""
from __future__ import annotations

import base64
import json
import re
import shlex
import time
from urllib.parse import urlencode

# Public test card numbers (Stripe's test set); never real cards.
CARDS = {
    "approved": ("visa", "4242424242424242"),
    "declined": ("visa", "4000000000000002"),
    "insufficient_funds": ("visa", "4000000000009995"),
    "expired": ("visa", "4000000000000069"),
    "pin_required": ("mastercard", "5555555555554444"),
    "timeout": ("visa", "4242424242424242"),
}
NFC_ACTION = "com.infinitebuild.NFC_TAP"
PRINT_TAG = "InfiniteBuildPrint"


async def tap_card(dev, package: str = "", outcome: str = "approved", amount: float = 0.0,
                   currency: str = "GBP", scheme: str = "") -> str:
    if outcome not in CARDS:
        raise ValueError(f"outcome must be one of: {', '.join(CARDS)}")
    brand, pan = CARDS[outcome]
    data = {"brand": brand, "pan": pan, "last4": pan[-4:], "outcome": outcome,
            "amount_minor": int(round(amount * 100)), "currency": currency, "time": int(time.time())}
    if dev.serial.startswith("web-"):
        await dev.page.evaluate("d => window.dispatchEvent(new CustomEvent('infinitebuild:nfc', {detail: d}))", data)
    elif dev.serial.startswith("ios-"):
        if not scheme:
            raise ValueError("iOS needs your app's URL scheme (e.g. scheme='platterpos')")
        from .ios import simctl
        await simctl("openurl", dev.udid, f"{scheme}://infinitebuild/nfc?{urlencode(data)}")
    else:
        extras = " ".join(f"--es {k} {shlex.quote(str(v))}" for k, v in data.items())
        target = f"-p {shlex.quote(package)} " if package else ""
        out = await dev.shell(f"am broadcast -a {NFC_ACTION} {target}{extras}")
        if "Broadcast completed" not in out and out.strip():
            raise RuntimeError(out.strip()[:200])
    return (f"tapped a {brand} card ending {pan[-4:]} ({outcome}) for {amount:.2f} {currency} on {dev.serial}. "
            "The app's debug build receives it (docs/POS_HARDWARE.md).")


# ------------------------------------------------------------ Bluetooth prints ---
_SEEN: dict[str, set] = {}
_LINE = re.compile(r"job=(\S+)\s+part=(\d+)/(\d+)\s+(\S+)")


def assemble(log: str) -> dict[str, bytes]:
    """job=<id> part=<i>/<n> <base64> lines -> complete jobs (bytes)."""
    parts: dict[str, dict[int, str]] = {}
    totals: dict[str, int] = {}
    for m in _LINE.finditer(log):
        job, i, n, b64 = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
        parts.setdefault(job, {})[i] = b64
        totals[job] = n
    out = {}
    for job, p in parts.items():
        if totals[job] > 4096 or sum(len(x) for x in p.values()) > 6_000_000:
            continue   # bigger than any real receipt: ignore
        if len(p) == totals[job]:
            try:
                out[job] = b"".join(base64.b64decode(p[i]) for i in range(1, totals[job] + 1))
            except (ValueError, KeyError):
                pass
    return out


async def collect_bluetooth_prints(dev) -> list[dict]:
    """Turn print jobs the app logged since last time into receipts."""
    from .printer import Parser, save
    if dev.serial.startswith(("ios-", "web-")):
        return []
    log = await dev.shell(f"logcat -d -v raw -s {PRINT_TAG}:I")
    seen = _SEEN.setdefault(dev.serial, set())
    saved = []
    for job, data in assemble(log).items():
        if job in seen:
            continue
        seen.add(job)
        p = Parser(f"{dev.serial} (bluetooth)")
        receipts = p.feed(data) + p.close()
        for r in receipts:
            if r.empty() and r.events in ([], ["status"]):
                continue
            saved.append(save(r))
    return saved


async def watch_bluetooth(interval: float = 10.0, active_minutes: float = 10.0) -> None:
    """Background loop in the dashboard: picks up Bluetooth print jobs from Android devices that were
    used recently. Idle devices aren't polled at all (that kept every emulator busy around the clock),
    and looking for print jobs doesn't count as using a device."""
    import asyncio
    import time
    from . import fleet
    from .resources import last_used
    while True:
        try:
            used, now = last_used(), time.time()
            if not any(now - t <= active_minutes * 60 for t in used.values()):
                await asyncio.sleep(interval)
                continue   # nothing used lately: not even a device listing
            for d in await fleet.devices("all", respect_claims=False, passive=True):
                if now - used.get(d.serial, 0) > active_minutes * 60:
                    continue
                if not fleet.is_web(d) and not fleet.is_ios(d):
                    try:
                        await collect_bluetooth_prints(d)
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(interval)


def hook_info() -> str:
    return json.dumps({"nfc_broadcast": NFC_ACTION, "print_log_tag": PRINT_TAG,
                       "print_log_format": "job=<id> part=<i>/<n> <base64 of up to 3000 bytes>",
                       "network_printer": "10.0.2.2:9100 (emulator) / localhost:9100 (iOS, web)"}, indent=1)
