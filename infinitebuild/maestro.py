"""Export InfiniteBuild YAML tests as Maestro flows, for teams that already run Maestro (or want
to take tests elsewhere). Steps Maestro has no equivalent for become comments."""
from __future__ import annotations

from pathlib import Path

import yaml

KEYS = {"BACK": "Back", "HOME": "Home", "ENTER": "Enter", "DEL": "Backspace", "TAB": "Tab",
        "VOLUME_UP": "Volume Up", "VOLUME_DOWN": "Volume Down", "POWER": "Power", "LOCK": "Lock"}


def _sel(arg):
    if isinstance(arg, str):
        return arg
    if isinstance(arg, dict):
        if "text" in arg:
            return arg["text"]
        if "id" in arg:
            return {"id": arg["id"].split("/")[-1]}
        if "desc" in arg:
            return arg["desc"]
        if "xy" in arg:
            x, y = arg["xy"]
            return {"point": f"{int(x)},{int(y)}"}
    return str(arg)


def step(s) -> list:
    """One InfiniteBuild step -> Maestro commands (a list; comments as ('#', text))."""
    if isinstance(s, str):
        op, arg = s, None
    else:
        (op, arg), = s.items()
    if op == "launch":
        return ["launchApp"]
    if op == "stop":
        return ["stopApp"]
    if op == "back":
        return ["back"]
    if op == "home":
        return [{"pressKey": "Home"}]
    if op in ("tap", "long_press"):
        target = _sel(arg)
        cmd = "tapOn" if op == "tap" else "longPressOn"
        return [{cmd: target}]
    if op == "type":
        return [{"inputText": str(arg)}]
    if op == "key":
        k = str(arg).upper().replace("KEYCODE_", "")
        return [{"pressKey": KEYS.get(k, k.title())}]
    if op == "assert_text":
        return [{"assertVisible": _sel(arg) if not isinstance(arg, dict) else _sel({k: v for k, v in arg.items() if k != "timeout"})}]
    if op == "assert_no_text":
        return [{"assertNotVisible": _sel(arg)}]
    if op == "wait_for":
        sel = _sel({k: v for k, v in arg.items() if k != "timeout"}) if isinstance(arg, dict) else arg
        to = (arg.get("timeout", 15) if isinstance(arg, dict) else 15) * 1000
        return [{"extendedWaitUntil": {"visible": sel, "timeout": int(to)}}]
    if op == "sleep":
        return [{"waitForAnimationToEnd": {"timeout": int(float(arg) * 1000)}}]
    if op == "swipe":
        if isinstance(arg, list) and len(arg) == 4:
            return [{"swipe": {"start": f"{arg[0]},{arg[1]}", "end": f"{arg[2]},{arg[3]}"}}]
        return [{"swipe": {"direction": str(arg).upper()}}]
    if op == "screenshot":
        return [{"takeScreenshot": str(arg or "screen")}]
    if op == "goto":
        return [{"openLink": str(arg)}]
    if op == "location" and isinstance(arg, dict):
        return [{"setLocation": {"latitude": arg.get("lat"), "longitude": arg.get("lon", arg.get("lng"))}}]
    if op == "repeat" and isinstance(arg, dict):
        inner = [c for sub in arg.get("steps", []) for c in step(sub)]
        return [{"repeat": {"times": int(arg.get("times", 1)), "commands": inner}}]
    return [("#", f"not supported in Maestro: {yaml.safe_dump(s, default_flow_style=True).strip()}")]


def convert(spec: dict) -> str:
    head = {"appId": spec.get("app", "com.example.app")}
    if spec.get("name"):
        head["name"] = spec["name"]
    if spec.get("tags"):
        head["tags"] = [str(t) for t in spec["tags"]]
    lines = [yaml.safe_dump(head, sort_keys=False).strip(), "---"]
    for s in spec["steps"]:
        for c in step(s):
            if isinstance(c, tuple):
                lines.append(f"# {c[1]}")
            else:
                lines.append(yaml.safe_dump([c], sort_keys=False, allow_unicode=True, default_flow_style=False).strip())
    return "\n".join(lines) + "\n"


def export_folder(tests: str | Path, out: str | Path) -> list[str]:
    from .agent import test_files
    from .testrunner import load
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    report = []
    for f in test_files(tests):
        try:
            spec = load(f)
        except Exception as e:  # noqa: BLE001
            report.append(f"skipped {f.name}: {e}")
            continue
        if spec.get("roles"):
            report.append(f"skipped {f.name}: multi-device scenarios have no Maestro equivalent")
            continue
        text = convert(spec)
        (out / f.name).write_text(text)
        n = text.count("# not supported")
        report.append(f"{f.name} -> {out / f.name}" + (f" ({n} step(s) left as comments)" if n else ""))
    return report
