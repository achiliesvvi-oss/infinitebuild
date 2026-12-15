"""Explore mode: crawl an app on its own, map every screen it can reach, catch
crashes, and write a YAML smoke test per screen found.

Algorithm: breadth-first over screens. A screen's identity is a hash of its
structure (classes + resource ids + clickable layout), so dynamic text such as
prices or timestamps doesn't create endless "new" screens. To reach a screen
the explorer relaunches the app and replays the taps that found it."""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import shlex
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .device import Device, Element

SKIP_WORDS = ("log out", "logout", "sign out", "delete", "remove account", "uninstall",
              "pay now", "place order", "purchase", "buy", "confirm payment", "call")


@dataclass
class Screen:
    sig: str
    path: list[dict]
    title: str
    screenshot: str
    actions: list[dict] = field(default_factory=list)
    explored: bool = False


def _signature(els: list[Element]) -> str:
    parts = sorted(f"{e.cls}|{e.rid}|{int(e.clickable)}|{e.bounds[1] // 80}" for e in els
                   if e.clickable or e.rid)
    return hashlib.sha1("\n".join(parts).encode(), usedforsecurity=False).hexdigest()[:12]


def _title(els: list[Element]) -> str:
    texts = [e.text for e in els if e.text and len(e.text) < 40]
    return texts[0] if texts else "(untitled)"


def _actions(els: list[Element], screen_h: int) -> list[dict]:
    acts, seen = [], set()
    for e in els:
        if not e.clickable:
            continue
        label = (e.text or e.desc).strip()
        if label and any(w in label.lower() for w in SKIP_WORDS):
            continue
        key = (e.rid, label, e.bounds[1] // 40)
        if key in seen or e.bounds[1] < screen_h * 0.03:
            continue
        seen.add(key)
        if label:
            acts.append({"tap": label})
        elif e.rid:
            acts.append({"tap": {"id": e.rid}})
        else:
            acts.append({"tap": {"xy": list(e.center)}})
    return acts


class Explorer:
    def __init__(self, dev: Device, package: str, out_dir: Path, max_screens: int = 40,
                 max_actions: int = 300, settle: float = 1.2, log=print):
        self.dev, self.pkg, self.out = dev, package, out_dir
        self.max_screens, self.max_actions, self.settle, self.log = max_screens, max_actions, settle, log
        self.screens: dict[str, Screen] = {}
        self.edges: list[dict] = []
        self.crashes: list[dict] = []
        self.actions_done = 0

    async def _foreground(self) -> str:
        out = await self.dev.shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -2")
        return out

    async def _do(self, action: dict) -> None:
        target = action["tap"]
        if isinstance(target, dict) and "xy" in target:
            await self.dev.tap(*target["xy"])
        else:
            q = {"text": target} if isinstance(target, str) else target
            el = await self.dev.wait_for(timeout=4, exact=isinstance(target, str), **q)
            await self.dev.tap(*el.center)
        self.actions_done += 1
        await asyncio.sleep(self.settle)

    async def _restart(self, path: list[dict]) -> None:
        await self.dev.stop_app(self.pkg)
        await self.dev.launch(self.pkg)
        await asyncio.sleep(self.settle * 2)
        for a in path:
            await self._do(a)

    async def _observe(self, path: list[dict]) -> Screen | None:
        if self.pkg not in await self._foreground():
            return None  # left the app (browser, dialer, crash dialog...)
        els = await self.dev.ui_elements()
        sig = _signature(els)
        if sig in self.screens:
            return self.screens[sig]
        if len(self.screens) >= self.max_screens:
            return None
        shot = self.out / f"screen_{len(self.screens):03d}_{sig}.png"
        shot.write_bytes(await self.dev.screenshot())
        w, h = await self.dev.size()
        s = Screen(sig, list(path), _title(els), str(shot), _actions(els, h))
        self.screens[sig] = s
        self.log(f"explore: new screen #{len(self.screens)} '{s.title}' ({len(s.actions)} actions)")
        return s

    async def _check_crash(self, path: list[dict]) -> bool:
        crashes = await self.dev.crashes(self.pkg)
        if crashes:
            self.crashes.append({"path": path, "crash": crashes[-1]})
            self.log(f"explore: CRASH after {path}")
            await self.dev.clear_logs()
            return True
        return False

    async def run(self) -> dict:
        self.out.mkdir(parents=True, exist_ok=True)
        await self.dev.clear_logs()
        await self._restart([])
        root = await self._observe([])
        if not root:
            raise RuntimeError(f"{self.pkg} did not come to the foreground")
        queue = deque([root.sig])
        t0 = time.monotonic()
        while queue and self.actions_done < self.max_actions:
            screen = self.screens[queue.popleft()]
            for action in screen.actions:
                if self.actions_done >= self.max_actions:
                    break
                try:
                    await self._restart(screen.path)
                    await self._do(action)
                except Exception as e:  # noqa: BLE001
                    self.log(f"explore: could not do {action}: {e}")
                    continue
                path = screen.path + [action]
                if await self._check_crash(path):
                    continue
                try:
                    found = await self._observe(path)
                except Exception:  # noqa: BLE001
                    found = None
                if found:
                    self.edges.append({"from": screen.sig, "to": found.sig, "action": action})
                    if not found.explored and found.sig not in queue and found is not screen:
                        queue.append(found.sig)
            screen.explored = True
        return self._write(time.monotonic() - t0)

    def _write(self, seconds: float) -> dict:
        tests_dir = self.out / "generated_tests"
        tests_dir.mkdir(exist_ok=True)
        for i, s in enumerate(self.screens.values()):
            steps = ["launch", {"sleep": 2}] + s.path + [
                {"sleep": 1}, {"assert_no_text": "has stopped"},
                {"screenshot": f"screen_{i:03d}"}, {"visual": f"{self.pkg}_screen_{s.sig}"}]
            (tests_dir / f"screen_{i:03d}.yaml").write_text(yaml.safe_dump(
                {"name": f"Reach '{s.title}'", "app": self.pkg, "steps": steps}, sort_keys=False))
        result = {
            "package": self.pkg, "device": self.dev.serial, "seconds": round(seconds, 1),
            "screens": [{"sig": s.sig, "title": s.title, "path": s.path, "screenshot": s.screenshot,
                         "actions": len(s.actions)} for s in self.screens.values()],
            "edges": self.edges, "crashes": self.crashes, "actions_done": self.actions_done,
            "tests_dir": str(tests_dir),
        }
        (self.out / "map.json").write_text(json.dumps(result, indent=2))
        return result


async def monkey(dev: Device, package: str, events: int = 3000, seed: int | None = None,
                 throttle_ms: int = 80) -> dict:
    """Random-input stress test (Android's monkey). Run it on 100 devices with
    different seeds to shake out rare crashes fast."""
    seed = seed if seed is not None else random.randint(1, 10**6)
    await dev.clear_logs()
    out = await dev.shell(
        f"monkey -p {shlex.quote(package)} -s {int(seed)} --throttle {int(throttle_ms)} --pct-syskeys 0 "
        f"--ignore-security-exceptions -v {int(events)}", timeout=events * throttle_ms / 1000 + 120)
    crashes = await dev.crashes(package)
    return {"device": dev.serial, "seed": seed, "crashes": crashes,
            "aborted": "Monkey aborted" in out or "// CRASH" in out}
