"""Compact screen snapshots with element refs, and "what changed" diffs after an action.

Instead of a screenshot after every tap, Claude gets:

    @e1 [text] "Welcome to Platter"
    @e2 [button] "Menu"
    @e3 [button] "Orders"

and after `tap_ref @e2` only the difference, once the screen has settled:

    tapped @e2 "Menu" · screen settled in 0.4s
    - [text] "Welcome to Platter"
    + @e1 [text] "Menu"
    + @e2 [button] "Shawarma"
    = 1 unchanged

Refs belong to the latest snapshot of that device (each action returns fresh ones).
"""
from __future__ import annotations

import asyncio
import time

_LAST: dict[str, list] = {}       # serial -> [(ref, element)] of the latest snapshot

ROLES = {"Button": "button", "ImageButton": "button", "EditText": "input", "TextView": "text",
         "ImageView": "image", "CheckBox": "checkbox", "Switch": "switch", "RadioButton": "radio",
         "ToggleButton": "switch", "Spinner": "dropdown", "SeekBar": "slider", "WebView": "web",
         "RecyclerView": "list", "ListView": "list", "ScrollView": "scroll", "TabWidget": "tabs"}


def role(e) -> str:
    cls = (e.cls or "").split(".")[-1]
    for k, v in ROLES.items():
        if cls.endswith(k):
            return v
    return "button" if e.clickable else (cls.lower() or "view")


def label(e) -> str:
    return e.text or e.desc or (e.rid.split("/")[-1] if e.rid else "")


def _key(e) -> tuple:
    return (role(e), label(e), e.rid)


def _keep(e, interactive_only: bool) -> bool:
    if interactive_only:
        return e.clickable or role(e) in ("input", "checkbox", "switch", "radio", "dropdown", "slider") or bool(e.text)
    return bool(label(e)) or e.clickable


def line(ref: str, e) -> str:
    lab = label(e)
    extra = f" id={e.rid.split('/')[-1]}" if e.rid and e.rid.split("/")[-1] != lab else ""
    return f"{ref} [{role(e)}] \"{lab}\"{extra}"


async def take(dev, interactive_only: bool = True) -> list[tuple[str, object]]:
    els = [e for e in await dev.ui_elements() if _keep(e, interactive_only)]
    refs = [(f"@e{i}", e) for i, e in enumerate(els, 1)]
    _LAST[dev.serial] = refs
    return refs


def render(refs) -> str:
    return "\n".join(line(r, e) for r, e in refs) or "(nothing on screen)"


def resolve(serial: str, ref: str):
    ref = ref.strip()
    if not ref.startswith("@"):
        ref = "@" + ref
    for r, e in _LAST.get(serial, []):
        if r == ref:
            return e
    raise ValueError(f"{ref} isn't in the latest snapshot of {serial}; call snapshot again")


def _sig(els) -> tuple:
    return tuple((_key(e), e.bounds) for e in els)


async def settle(dev, timeout: float = 3.0, interval: float = 0.3) -> tuple[list, float]:
    """Wait until two UI dumps in a row are the same (animations done, screen loaded)."""
    t0 = time.monotonic()
    prev = None
    els = []
    while True:
        try:
            els = await dev.ui_elements()
        except Exception:  # noqa: BLE001 - a dump during an animation can fail
            els = []
        sig = _sig(els)
        if sig == prev or time.monotonic() - t0 > timeout:
            return els, round(time.monotonic() - t0, 2)
        prev = sig
        await asyncio.sleep(interval)


def diff(before: list, after_refs: list) -> str:
    """+ added, - removed, = count of unchanged (compared by role + label + id)."""
    old = [_key(e) for _, e in before]
    rem = list(old)
    out_add, unchanged = [], 0
    for r, e in after_refs:
        k = _key(e)
        if k in rem:
            rem.remove(k)
            unchanged += 1
        else:
            out_add.append("+ " + line(r, e))
    out_rem = [f"- [{k[0]}] \"{k[1]}\"" for k in rem]
    lines = out_rem + out_add
    if unchanged:
        lines.append(f"= {unchanged} unchanged")
    return "\n".join(lines) or "(no visible change)"


async def act(dev, do, what: str, interactive_only: bool = True) -> str:
    """Run an action, wait for the screen to settle, return what changed plus fresh refs."""
    before = _LAST.get(dev.serial) or await take(dev, interactive_only)
    await do()
    await asyncio.sleep(0.15)
    els, secs = await settle(dev)
    refs = [(f"@e{i}", e) for i, e in enumerate((e for e in els if _keep(e, interactive_only)), 1)]
    _LAST[dev.serial] = refs
    return f"{what} · settled in {secs}s\n{diff(before, refs)}"
