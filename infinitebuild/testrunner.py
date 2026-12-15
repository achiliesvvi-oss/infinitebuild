"""Run a YAML test case on many devices at once.

Example (tests/example.yaml):

    name: Settings smoke test
    app: com.android.settings      # package to launch for `launch`
    apk: ./build/app.apk           # optional, installed on every device first
    clear_data: false
    steps:
      - launch
      - wait_for: "Network"          # wait until text is on screen (15 s)
      - tap: "Network & internet"    # tap by visible text / content-desc
      - tap: {id: "search_action_bar"}
      - tap: {xy: [360, 900]}
      - type: "hello world"
      - key: ENTER
      - swipe: [360, 1000, 360, 300]
      - back
      - sleep: 1
      - assert_text: "Settings"
      - assert_no_text: "has stopped"
      - screenshot: home
      - shell: "settings get global airplane_mode_on"
      - visual: home_screen          # compare against baselines/home_screen/<WxH>.png
      - network: slow3g              # good|wifi|4g|3g|slow3g|edge|flaky|offline
      - mock: {match: "/api/menu", status: 500, body: {error: "boom"}}
      - unmock
      - posthog_flags: {new-checkout: true, pricing: variant-b}   # forced for this test, then cleared
      - assert_event: checkout                                   # PostHog event sent by the app
      - assert_event: {name: checkout, properties: {amount: 12.5}, within: 10}
      - assert_no_event: payment_failed
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from .device import AdbError, Device
from .fleet import gather_limited
from .accounts import mask as mask_secrets, resolve as resolve_secrets


@dataclass
class DeviceResult:
    serial: str
    passed: bool = False
    seconds: float = 0.0
    failed_step: int | None = None
    step: str | None = None
    error: str | None = None
    screenshots: list[str] = field(default_factory=list)
    crashes: list[str] = field(default_factory=list)
    api_calls: int = 0
    api_errors: list[str] = field(default_factory=list)
    visual: list[str] = field(default_factory=list)
    healed: list[dict] = field(default_factory=list)


def load(path: str | Path) -> dict:
    spec = yaml.safe_load(Path(path).read_text())
    if not isinstance(spec, dict) or not isinstance(spec.get("steps"), list):
        raise ValueError("test file needs a top-level 'steps:' list")
    spec.setdefault("name", Path(path).stem)
    base = Path(path).resolve().parent
    if spec.get("apk"):
        spec["apk"] = str((base / spec["apk"]).resolve())
    return spec


def _q(arg) -> dict:
    """Normalise a target: "text" | {text|id|desc|xy: ...}."""
    if isinstance(arg, str):
        return {"text": arg}
    if isinstance(arg, dict):
        return arg
    raise ValueError(f"bad target {arg!r}")


async def _wait_or_heal(dev, q: dict, timeout: float, spec: dict, res, step):
    """wait_for, and if the selector no longer matches, find the element it most likely meant."""
    try:
        return await dev.wait_for(timeout=timeout, **q)
    except AdbError:
        if not spec.get("heal", True) or "xy" in q:
            raise
        from .agent import heal_find
        hit = await heal_find(dev, q)
        if not hit:
            raise
        el, label, score = hit
        res.healed.append({"step": json.dumps(step), "was": q.get("text") or q.get("desc") or q.get("id"),
                           "now": label, "score": round(score, 2)})
        return el


async def _analytics_assert(dev, op: str, arg, res) -> None:
    """assert_event: checkout | {name: checkout, properties: {amount: 12.5}, within: 10, count: 1}
    assert_no_event: crash_reported | {name: ..., within: 3}"""
    from . import posthog
    want = {"name": arg} if isinstance(arg, str) else dict(arg or {})
    name = want.get("name") or want.get("event")
    if not name:
        raise ValueError(f"{op} needs an event name")
    props = want.get("properties") or {}
    count = int(want.get("count", 1))
    within = float(want.get("within", 10 if op == "assert_event" else 3))
    since = res.__dict__.get("_t0", 0)
    deadline = time.monotonic() + within
    while True:
        hits = [e for e in posthog.read(device=dev.serial, since=since, name=name) if posthog.matches(e, props)]
        if op == "assert_event" and len(hits) >= count:
            return
        if op == "assert_no_event" and hits:
            raise AdbError(f"analytics event '{name}' was sent but shouldn't be: {json.dumps(hits[-1].get('properties'), default=str)[:200]}")
        if time.monotonic() >= deadline:
            break
        await asyncio.sleep(0.5)
    if op == "assert_event":
        seen = sorted({e["event"] for e in posthog.read(device=dev.serial, since=since)})
        detail = f" with {json.dumps(props, default=str)}" if props else ""
        raise AdbError(f"analytics event '{name}'{detail} wasn't sent within {within:g}s"
                       f" (seen: {', '.join(seen[:15]) or 'no PostHog events'})")


def clear_test_flags(dev, res) -> None:
    if res.__dict__.get("_ph_flags"):
        from . import posthog
        posthog.set_flags(dev.serial, None)


async def run_step(dev: Device, step, spec: dict, out: Path, res: DeviceResult) -> None:
    if isinstance(step, str):
        op, arg = step, None
    elif isinstance(step, dict) and len(step) == 1:
        op, arg = next(iter(step.items()))
    else:
        raise ValueError(f"bad step {step!r}")

    if op == "launch":
        await dev.launch(arg or spec.get("url") or spec.get("app"))
    elif op == "goto":
        await dev.goto(str(arg))
    elif op == "stop":
        await dev.stop_app(arg or spec["app"])
    elif op == "tap":
        q = _q(arg)
        if "xy" in q:
            await dev.tap(*q["xy"])
        else:
            timeout = q.pop("timeout", 10)
            el = await _wait_or_heal(dev, q, timeout, spec, res, step)
            await dev.tap(*el.center)
    elif op == "long_press":
        q = _q(arg)
        x, y = q["xy"] if "xy" in q else (await dev.wait_for(**q)).center
        await dev.long_press(x, y)
    elif op == "type":
        await dev.type_text(str(arg))
    elif op == "key":
        await dev.key(arg)
    elif op == "back":
        await dev.key("BACK")
    elif op == "home":
        await dev.key("HOME")
    elif op == "swipe":
        await dev.swipe(*arg)
    elif op == "sleep":
        await asyncio.sleep(float(arg))
    elif op == "wait_for":
        q = _q(arg)
        timeout = q.pop("timeout", 15)
        await _wait_or_heal(dev, q, timeout, spec, res, step)
    elif op == "assert_text":  # assertions are never healed: changed text may be the bug
        q = _q(arg)
        timeout = q.pop("timeout", 5)
        await dev.wait_for(timeout=timeout, **q)
    elif op in ("assert_event", "assert_no_event"):
        await _analytics_assert(dev, op, arg, res)
    elif op == "posthog_flags":
        from . import posthog
        if not isinstance(arg, dict):
            raise ValueError("posthog_flags: {flag-name: true/false or a variant}")
        posthog.set_flags(dev.serial, arg)
        res.__dict__["_ph_flags"] = True
    elif op == "assert_no_text":
        if await dev.find(**_q(arg)):
            raise AdbError(f"unexpected element on screen: {arg}")
    elif op == "screenshot":
        p = out / f"{len(res.screenshots):02d}_{arg or 'shot'}.png"
        p.write_bytes(await dev.screenshot())
        res.screenshots.append(str(p))
    elif op == "shell":
        from .policy import denied
        why = denied("shell", {"device": getattr(dev, "serial", "")})
        if why:
            raise PermissionError(f"`shell` step refused: {why}")
        await dev.shell(str(arg))
    elif op == "visual":
        from . import visual
        q = {"name": arg} if isinstance(arg, str) else dict(arg)
        await asyncio.sleep(float(q.get("settle", 0.8)))  # let animations finish
        vr = visual.compare(q["name"], await dev.frame(), out,
                            float(q.get("threshold", spec.get("visual_threshold", 0.5))),
                            masks=q.get("masks"))
        res.visual.append(vr.line())
        if vr.diff:
            res.screenshots.append(vr.diff)
        if vr.status == "changed" and spec.get("fail_on_visual_change", True):
            raise AdbError(f"visual change on '{q['name']}': {vr.changed_pct:.2f}% of screen differs")
    elif op == "network":
        from . import network
        q = {"preset": arg} if isinstance(arg, str) else dict(arg)
        network.set_conditions([dev.serial], **q)
    elif op == "mock":
        from . import network
        q = dict(arg)
        q.setdefault("device", dev.serial)
        network.add_mock(**q)
    elif op == "unmock":
        from . import network
        for m in network.list_mocks():
            if m["device"] == dev.serial:
                network.remove_mock(m["id"])
    elif op in ("receipt", "assert_receipt"):
        # wait for a receipt (printed during this test) containing the text
        from . import printer
        q = {"contains": arg} if isinstance(arg, str) else dict(arg)
        deadline = time.monotonic() + float(q.get("timeout", 20))
        since = res.__dict__.setdefault("_t0", time.time() - 600)
        while True:
            hits = printer.list_receipts(since, q.get("contains"))
            if hits:
                res.screenshots.append(str(printer.RECEIPTS / f"{hits[-1]['id']}.png"))
                break
            if time.monotonic() > deadline:
                raise AdbError(f"no receipt containing {q.get('contains')!r} was printed")
            await asyncio.sleep(0.5)
    elif op == "drawer_opened":
        from . import printer
        since = res.__dict__.setdefault("_t0", time.time() - 600)
        deadline = time.monotonic() + float(arg or 10)
        while not any("drawer" in m["events"] for m in printer.list_receipts(since)):
            if time.monotonic() > deadline:
                raise AdbError("the cash drawer was not opened")
            await asyncio.sleep(0.5)
    elif op == "scan":
        q = {"code": arg} if isinstance(arg, (str, int)) else dict(arg)
        await dev.scan(str(q["code"]), q.get("mode", spec.get("scan_mode", "keyboard")))
    elif op in ("offline", "network_cut"):
        await dev.set_network(False)
        try:
            await asyncio.sleep(float(arg or 10))
        finally:
            await dev.set_network(True)
    elif op == "pay":
        from . import network
        q = {"outcome": arg} if isinstance(arg, str) else dict(arg)
        network.payment_outcome(q.get("provider", spec.get("payments", "stripe")), q["outcome"], dev.serial,
                                q.get("match"))
    elif op == "mark":
        res.__dict__.setdefault("_marks", []).append((str(arg), time.time()))
    elif op == "repeat":
        q = dict(arg)
        every = float(q.get("every", 0))
        for k in range(int(q.get("times", 1))):
            t_iter = time.monotonic()
            for sub in q["steps"]:
                await run_step(dev, sub, spec, out, res)
            if every:
                await asyncio.sleep(max(0.0, every - (time.monotonic() - t_iter)))
    elif op == "location":
        lat, lng = arg
        await dev.set_location(float(lat), float(lng))
    elif op == "accessibility":  # {max_errors: 0, max_warnings: 99} or just `accessibility`
        from .a11y import check, format_result
        opts = arg if isinstance(arg, dict) else {}
        r = await check(dev, contrast_check=opts.get("contrast", True))
        if r["errors"] > int(opts.get("max_errors", 0)) or r["warnings"] > int(opts.get("max_warnings", 10 ** 6)):
            raise AssertionError(format_result(r))
    elif op == "start_time":  # {max_ms: 2000, runs: 3}
        from .perf import start_time
        opts = arg if isinstance(arg, dict) else {"max_ms": arg}
        r = await start_time(dev, opts.get("app", spec.get("app")), int(opts.get("runs", 3)))
        if opts.get("max_ms") and r["median_ms"] > int(opts["max_ms"]):
            raise AssertionError(f"app took {r['median_ms']}ms to start (limit {opts['max_ms']}ms; runs {r['runs']})")
    elif op == "reset_frames":
        from .perf import reset_frames
        await reset_frames(dev, spec.get("app"))
    elif op == "jank":  # {max_percent: 10}: janky frames since reset_frames
        from .perf import format_frames, frames
        opts = arg if isinstance(arg, dict) else {"max_percent": arg}
        f = await frames(dev, spec.get("app"))
        if f["janky_percent"] > float(opts.get("max_percent", 10)):
            raise AssertionError(format_frames(f))
    elif op == "fold":
        from .perf import fold
        await fold(dev, False)
    elif op == "unfold":
        from .perf import fold
        await fold(dev, True)
    elif op == "tap_card":  # {outcome: approved, amount: 12.50}
        from .pos_hw import tap_card
        opts = arg if isinstance(arg, dict) else {"outcome": arg or "approved"}
        await tap_card(dev, spec.get("app") or "", opts.get("outcome", "approved"), float(opts.get("amount", 0)),
                       opts.get("currency", "GBP"), opts.get("scheme", spec.get("scheme", "")))
    else:
        raise ValueError(f"unknown step '{op}'")


async def run_on_device(dev: Device, spec: dict, run_dir: Path) -> DeviceResult:
    res = DeviceResult(serial=dev.serial)
    out = run_dir / dev.serial.replace(":", "_")
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    wall0 = time.time()
    res.__dict__["_t0"] = wall0  # receipts/drawer steps only count what this test printed
    try:
        await dev.clear_logs()
    except Exception:  # noqa: BLE001
        pass
    try:
        if spec.get("apk") and not dev.serial.startswith("web-"):
            await dev.install(spec["apk"])
        if spec.get("clear_data") and spec.get("app"):
            await dev.clear_app(spec["app"])
        for n, step in enumerate(spec["steps"]):
            res.failed_step, res.step = n, json.dumps(step)
            await run_step(dev, resolve_secrets(step), spec, out, res)
        res.passed, res.failed_step, res.step = True, None, None
    except Exception as e:  # noqa: BLE001
        res.error = mask_secrets(f"{type(e).__name__}: {e}")
        try:
            p = out / "FAILURE.png"
            p.write_bytes(await dev.screenshot())
            res.screenshots.append(str(p))
        except Exception:  # noqa: BLE001
            pass
    clear_test_flags(dev, res)
    # crashes/ANRs fail the test even if every step "passed"
    try:
        res.crashes = await dev.crashes(spec.get("app"))
        if res.crashes:
            import re as _re
            exc = _re.search(r"((?:[\w$]+\.)+[\w$]*(?:Exception|Error)[^\n]*)", res.crashes[-1])
            what = exc.group(1).strip() if exc else ("ANR (app froze)" if "ANR" in res.crashes[-1] else "crash")
            if res.passed and spec.get("fail_on_crash", True):
                res.passed = False
                res.error = f"APP CRASHED: {what}"
            elif not res.passed:
                res.error = f"APP CRASHED: {what} (then: {res.error})"
    except Exception:  # noqa: BLE001
        pass
    # API calls this device made during the test
    from . import network
    flows = network.read_flows(device=dev.serial, since=wall0)
    res.api_calls = len(flows)
    res.api_errors = [f"{r['status'] or r['error']} {r['method']} {r['url'][:160]} (id {r['id']})"
                      for r in flows if r["error"] or (r["status"] or 0) >= 400][:25]
    if res.api_errors and res.passed and spec.get("fail_on_api_error", False):
        res.passed = False
        res.error = f"{len(res.api_errors)} API calls failed"
    res.seconds = round(time.monotonic() - t0, 2)
    return res


async def run_test(path: str | Path, devs: list[Device], runs_root: str | Path = "runs",
                   parallel: int = 100) -> dict:
    spec = load(path)
    if spec.get("roles"):
        return await run_scenario(path, runs_root)
    platform = spec.get("platform", "all")  # android | web | all
    if platform == "web":
        devs = [d for d in devs if d.serial.startswith("web-")]
    elif platform == "android":
        devs = [d for d in devs if not d.serial.startswith("web-")]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = Path(runs_root) / f"{stamp}-{Path(path).stem}"
    run_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    wall0 = time.time()
    results = await gather_limited((run_on_device(d, spec, run_dir) for d in devs), parallel)
    rows = [r if isinstance(r, DeviceResult) else DeviceResult(serial="?", error=str(r)) for r in results]
    from . import network
    serial_set = {d.serial for d in devs}
    api = network.report([f for f in network.read_flows(since=wall0) if f["device"] in serial_set])
    summary = {
        "test": spec["name"],
        "devices": len(rows),
        "passed": sum(r.passed for r in rows),
        "failed": sum(not r.passed for r in rows),
        "wall_seconds": round(time.monotonic() - t0, 2),
        "run_dir": str(run_dir),
        "crashed_devices": sum(bool(r.crashes) for r in rows),
        "api": api,
        "results": [asdict(r) for r in rows],
    }
    summary["file"] = str(path)
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


async def load_test(path: str | Path, devs: list, iterations: int = 5, ramp_seconds: float = 0,
                    runs_root: str | Path = "runs") -> dict:
    """Every device runs the test `iterations` times back to back, all devices at
    once (optionally ramped in over ramp_seconds). Reports how your BACKEND held up:
    API latency percentiles and error rate per wave, plus test pass rate."""
    from . import network

    spec = load(path)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = Path(runs_root) / f"{stamp}-load-{Path(path).stem}"
    run_dir.mkdir(parents=True, exist_ok=True)
    wall0 = time.time()
    t0 = time.monotonic()

    async def worker(k: int, dev):
        if ramp_seconds and len(devs) > 1:
            await asyncio.sleep(ramp_seconds * k / (len(devs) - 1))
        out = []
        for it in range(iterations):
            r = await run_on_device(dev, spec, run_dir / f"iter{it:02d}")
            out.append(r)
        return out

    per_dev = await asyncio.gather(*(worker(k, d) for k, d in enumerate(devs)), return_exceptions=True)
    rows = [r for x in per_dev if isinstance(x, list) for r in x]
    serial_set = {d.serial for d in devs}
    flows = [f for f in network.read_flows(since=wall0) if f["device"] in serial_set]
    timeline = []
    if flows:
        start = min(f["ts"] for f in flows)
        buckets: dict[int, list] = {}
        for f in flows:
            buckets.setdefault(int((f["ts"] - start) // 10), []).append(f)
        for b in sorted(buckets):
            fs = buckets[b]
            ms = sorted(f["ms"] for f in fs)
            timeline.append({
                "t": b * 10, "calls": len(fs), "rps": round(len(fs) / 10, 1),
                "p50_ms": ms[len(ms) // 2], "p95_ms": ms[min(len(ms) - 1, int(len(ms) * 0.95))],
                "error_pct": round(100 * sum(1 for f in fs if f["error"] or (f["status"] or 0) >= 400) / len(fs), 1),
            })
    summary = {
        "test": spec["name"], "devices": len(devs), "iterations": iterations,
        "runs": len(rows), "passed": sum(r.passed for r in rows),
        "wall_seconds": round(time.monotonic() - t0, 1), "run_dir": str(run_dir),
        "api": network.report(flows), "timeline": timeline,
    }
    (run_dir / "load_summary.json").write_text(json.dumps(summary, indent=2))
    return summary



# ------------------------------------------------------- multi-device ---
async def run_scenario(path: str | Path, runs_root: str | Path = "runs") -> dict:
    """One test across several devices, e.g. customer phone -> KDS -> POS.

        name: Order reaches the kitchen
        roles:                          # role: device name, serial or fleet index
          customer: "Customer phone"
          kitchen: "Kitchen display"
          till: 2
        steps:
          - on: customer
            tap: "Place order"
          - mark: order placed
          - on: kitchen
            wait_for: {text: "Order #", timeout: 30}
          - mark: on the kitchen screen   # hop time = time since the previous mark
          - on: till
            receipt: "TOTAL"
          - repeat: {times: 20, every: 3, steps: [{on: customer, tap: "Place order"}]}   # rush hour
    """
    from .fleet import devices as find_devices

    spec = load(path)
    roles: dict[str, object] = {}
    for role, sel in spec["roles"].items():
        found = await find_devices(str(sel))
        if len(found) != 1:
            raise ValueError(f"role '{role}' -> '{sel}' matched {len(found)} devices (need exactly 1)")
        roles[role] = found[0]
    default = next(iter(roles))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = Path(runs_root) / f"{stamp}-{Path(path).stem}"
    res = DeviceResult(serial="scenario: " + ", ".join(f"{r}={d.serial}" for r, d in roles.items()))
    res.__dict__["_t0"] = time.time()
    marks: list[tuple[str, float]] = [("start", time.time())]
    res.__dict__["_marks"] = marks
    for d in roles.values():
        try:
            await d.clear_logs()
        except Exception:  # noqa: BLE001
            pass
    t0 = time.monotonic()
    wall0 = time.time()

    async def do(step, n_label: str):
        role = default
        # "on:" is read by YAML as the boolean True, so accept True, "on" and "device" as the role key
        role_keys = [k for k in ("on", True, "device") if isinstance(step, dict) and k in step]
        if role_keys:
            role = str(step[role_keys[0]])
            step = {k: v for k, v in step.items() if k not in role_keys}
            if role not in roles:
                raise ValueError(f"unknown role '{role}' (roles: {', '.join(roles)})")
        if isinstance(step, dict) and len(step) == 1 and "repeat" in step:
            q = dict(step["repeat"])
            every = float(q.get("every", 0))
            for k in range(int(q.get("times", 1))):
                t_iter = time.monotonic()
                for j, sub in enumerate(q["steps"]):
                    await do(sub, f"{n_label}.{k + 1}.{j}")
                if every:
                    await asyncio.sleep(max(0.0, every - (time.monotonic() - t_iter)))
            return
        res.failed_step, res.step = n_label, f"[{role}] " + json.dumps(step)
        out = run_dir / role
        out.mkdir(parents=True, exist_ok=True)
        await run_step(roles[role], resolve_secrets(step), {**spec, "app": spec.get("apps", {}).get(role, spec.get("app"))}, out, res)

    try:
        for n, step in enumerate(spec["steps"]):
            await do(step, str(n))
        res.passed, res.failed_step, res.step = True, None, None
    except Exception as e:  # noqa: BLE001
        res.error = mask_secrets(f"{type(e).__name__}: {e}")
        for role, d in roles.items():
            try:
                p = run_dir / role / "FAILURE.png"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(await d.screenshot())
                res.screenshots.append(str(p))
            except Exception:  # noqa: BLE001
                pass
    for role, d in roles.items():
        try:
            for c in await d.crashes(spec.get("apps", {}).get(role, spec.get("app"))):
                res.crashes.append(f"[{role}] {c}")
        except Exception:  # noqa: BLE001
            pass
    if res.crashes and res.passed:
        res.passed, res.error = False, "APP CRASHED during the scenario (see crashes)"
    res.seconds = round(time.monotonic() - t0, 2)
    timeline = []
    for (a, ta), (b, tb) in zip(marks, marks[1:]):
        timeline.append({"from": a, "to": b, "seconds": round(tb - ta, 2)})
    from . import network
    serials = {d.serial for d in roles.values()}
    api = network.report([f for f in network.read_flows(since=wall0) if f["device"] in serials])
    summary = {
        "test": spec["name"], "scenario": True, "devices": len(roles), "passed": int(res.passed),
        "failed": int(not res.passed), "wall_seconds": res.seconds, "run_dir": str(run_dir),
        "timeline": timeline, "crashed_devices": len({c.split("]")[0] for c in res.crashes}), "api": api,
        "results": [asdict(res)],
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary
