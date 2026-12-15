"""PostHog inside the device farm.

Apps under test send analytics to PostHog. InfiniteBuild sees those calls on every device (the capture
proxy for Android/iOS, the browser for web devices) and:

* decodes every format the SDKs send (capture v1 `/i/v1/analytics/events`, `/i/v0/e`, `/batch`,
  `/e`, `/capture`, gzip, deflate, `gzip-js`, base64 forms) into plain events, tagged with the device;
* by default keeps test events out of your real PostHog project (`hold`: the app gets a normal
  "ok" answer and nothing leaves this computer); `forward` sends them on as usual;
* lets a test or Claude force feature flags per device (`/flags` and the older `/decide` answers
  are patched), so every variant can be tested side by side;
* gives tests `assert_event` / `assert_no_event`, Claude the `analytics_events` tool, and ticket
  reports a before/after list of which events changed.

Self-hosted PostHog or a reverse proxy: list its host names in INFINITEBUILD_POSTHOG_HOSTS.
"""
from __future__ import annotations

import base64
import gzip
import json
import os
import re
import time
import uuid as _uuid
import zlib
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

NET_DIR = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild")) / "network"
EVENTS = NET_DIR / "posthog.jsonl"
FLAGS = NET_DIR / "posthog_flags.json"      # {serial | "all": {flag: value}}
SETTINGS = NET_DIR / "posthog.json"         # {"mode": "hold" | "forward"}
MAX_DECODED = 4 * 1024 * 1024                # bytes of one request we decode
MAX_PROPS_JSON = 8000                        # characters of properties kept per event

CAPTURE_PATHS = re.compile(r"^/(?:i/v1/(?:analytics|ai)/events|i/v0/e|e|capture|batch|track|engage|s)/?$")
FLAG_PATHS = re.compile(r"^/(?:flags|decide)/?$")
DEFAULT_HOSTS = ("posthog.com",)


# ===================================================================== which calls ===
def hosts() -> tuple[str, ...]:
    extra = tuple(h.strip().lower() for h in os.environ.get("INFINITEBUILD_POSTHOG_HOSTS", "").split(",") if h.strip())
    return DEFAULT_HOSTS + extra


def _host_ok(host: str) -> bool:
    host = (host or "").lower().split(":")[0]
    return any(host == h or host.endswith("." + h) for h in hosts())


def kind(url: str) -> str | None:
    """'capture', 'flags' or None for a URL."""
    u = urlsplit(url)
    if not _host_ok(u.hostname or ""):
        return None
    path = u.path or "/"
    if CAPTURE_PATHS.match(path):
        return "capture"
    if FLAG_PATHS.match(path):
        return "flags"
    return None


def mode() -> str:
    m = os.environ.get("INFINITEBUILD_POSTHOG_MODE", "")
    if not m:
        try:
            m = json.loads(SETTINGS.read_text()).get("mode", "")
        except (OSError, ValueError):
            m = ""
    return "forward" if m == "forward" else "hold"


def set_mode(m: str) -> str:
    if m not in ("hold", "forward"):
        raise ValueError("mode is 'hold' (test events stay here) or 'forward' (they reach PostHog)")
    NET_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps({"mode": m}))
    return m


# ====================================================================== decoding ===
def _inflate(data: bytes, enc: str) -> bytes:
    enc = (enc or "").lower().strip()
    if enc in ("gzip", "x-gzip", "gzip-js"):
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out = d.decompress(data, MAX_DECODED)
    elif enc == "deflate":
        try:
            out = zlib.decompressobj().decompress(data, MAX_DECODED)
        except zlib.error:
            out = zlib.decompressobj(-zlib.MAX_WBITS).decompress(data, MAX_DECODED)
    elif enc == "br":
        import brotli  # type: ignore  # optional; mitmproxy installs it
        out = brotli.decompress(data)[:MAX_DECODED]
    elif enc == "zstd":
        import zstandard  # type: ignore  # optional
        out = zstandard.ZstdDecompressor().decompressobj().decompress(data)[:MAX_DECODED]
    else:
        out = data[:MAX_DECODED]
    return out


def _json_from(raw: bytes, ctype: str) -> object:
    text = raw.decode("utf-8", "replace").strip()
    if "x-www-form-urlencoded" in ctype or (text.startswith("data=") and not text.startswith("data={")):
        form = parse_qs(text)
        text = (form.get("data") or [""])[0]
    if text and text[0] not in "[{":
        try:  # posthog-js base64 / older mobile SDKs
            text = base64.b64decode(text + "=" * (-len(text) % 4)).decode("utf-8", "replace")
        except (ValueError, UnicodeDecodeError):
            return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def parse(url: str, headers: dict, body: bytes | str | None) -> list[dict]:
    """The events in one capture request, whatever the SDK and encoding."""
    if not body:
        return []
    raw = body.encode() if isinstance(body, str) else body
    h = {k.lower(): str(v) for k, v in (headers or {}).items()}
    q = parse_qs(urlsplit(url).query)
    enc = h.get("content-encoding", "") or (q.get("compression") or [""])[0]
    if enc in ("lz64", "lz-string"):
        return [{"event": "(compressed with lz64: not decoded)", "properties": {}}]
    try:
        raw = _inflate(raw, enc)
    except Exception:  # noqa: BLE001 - not what the header said: try the bytes as they are
        try:
            raw = gzip.decompress(raw)[:MAX_DECODED]
        except Exception:  # noqa: BLE001
            pass
    data = _json_from(raw, h.get("content-type", ""))
    if isinstance(data, dict) and isinstance(data.get("batch"), list):
        items = data["batch"]
    elif isinstance(data, dict) and isinstance(data.get("data"), (list, dict)):
        items = data["data"] if isinstance(data["data"], list) else [data["data"]]
    elif isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = [data]
    else:
        return []
    out = []
    for e in items[:1000]:
        if not isinstance(e, dict) or not e.get("event"):
            continue
        props = e.get("properties") if isinstance(e.get("properties"), dict) else {}
        props = {k: v for k, v in props.items() if k not in ("token", "api_key", "$lib_custom_api_host")}
        if len(json.dumps(props, default=str)) > MAX_PROPS_JSON:
            props = {k: v for k, v in props.items() if not str(k).startswith("$")} or {"(properties)": "too big"}
        out.append({"event": str(e["event"])[:200],
                    "distinct_id": str(e.get("distinct_id") or props.get("distinct_id") or "")[:200],
                    "uuid": str(e.get("uuid") or props.get("$insert_id") or ""),
                    "timestamp": e.get("timestamp") or "",
                    "properties": props})
    return out


# ===================================================================== recording ===
def record(device: str, url: str, events: list[dict], held: bool) -> None:
    if not events:
        return
    NET_DIR.mkdir(parents=True, exist_ok=True)
    now = time.time()
    new = not EVENTS.exists()
    with open(EVENTS, "a") as f:
        for e in events:
            f.write(json.dumps({"ts": now, "device": device, "host": urlsplit(url).hostname, "held": held, **e},
                               default=str) + "\n")
    if new:
        try:
            os.chmod(EVENTS, 0o600)   # events can carry test users' details
        except OSError:
            pass


def read(device: str | None = None, since: float = 0, name: str | None = None, limit: int = 5000) -> list[dict]:
    if not EVENTS.exists():
        return []
    out = []
    with open(EVENTS) as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("ts", 0) < since:
                continue
            if device and device != "all" and r.get("device") != device:
                continue
            if name and r.get("event") != name:
                continue
            out.append(r)
    return out[-limit:]


def prune(days: float = 7) -> None:
    if not EVENTS.exists():
        return
    cut = time.time() - days * 86400
    keep = []
    for ln in EVENTS.read_text().splitlines():
        try:
            if json.loads(ln).get("ts", 0) >= cut:
                keep.append(ln)
        except ValueError:
            continue
    EVENTS.write_text("\n".join(keep) + ("\n" if keep else ""))


# ======================================================================= answers ===
def held_answer(url: str, events: list[dict]) -> tuple[int, dict]:
    """What PostHog would answer, so the SDK is happy and doesn't retry."""
    path = urlsplit(url).path
    if path.startswith("/i/v1/"):
        return 200, {"results": {(e.get("uuid") or str(_uuid.uuid4())): {"result": "ok"} for e in events}}
    return 200, {"status": 1}


# ========================================================================= flags ===
def flag_overrides(device: str) -> dict:
    try:
        all_ = json.loads(FLAGS.read_text())
    except (OSError, ValueError):
        return {}
    return {**all_.get("all", {}), **all_.get(device, {})}


def set_flags(device: str, flags: dict | None) -> dict:
    """Force flags for a device ('all' for every device). None or {} clears them."""
    NET_DIR.mkdir(parents=True, exist_ok=True)
    try:
        all_ = json.loads(FLAGS.read_text())
    except (OSError, ValueError):
        all_ = {}
    if flags:
        for k, v in flags.items():
            if not isinstance(k, str) or len(k) > 200 or not isinstance(v, (bool, str, int, float)):
                raise ValueError("flags: {name: true/false or a variant name}")
        all_[device] = {**all_.get(device, {}), **flags}
    else:
        all_.pop(device, None)
    FLAGS.write_text(json.dumps(all_, indent=1))
    return all_.get(device, {})


def patch_flags(body: bytes | str | None, overrides: dict) -> bytes:
    """Put the forced flags into a /flags (v2) or /decide answer, keeping everything else."""
    try:
        data = json.loads(body or b"{}") if body else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if not overrides:
        return json.dumps(data).encode()
    flags = data.get("flags") if isinstance(data.get("flags"), dict) else {}
    legacy = data.get("featureFlags") if isinstance(data.get("featureFlags"), dict) else {}
    for k, v in overrides.items():
        enabled = bool(v) if not isinstance(v, str) else True
        variant = v if isinstance(v, str) else None
        old = flags.get(k) if isinstance(flags.get(k), dict) else {}
        flags[k] = {**old, "key": k, "enabled": enabled, "variant": variant,
                    "reason": {"code": "override", "description": "forced by InfiniteBuild"},
                    "metadata": old.get("metadata") or {}}
        legacy[k] = variant if variant is not None else enabled
    data["flags"], data["featureFlags"] = flags, legacy
    data.setdefault("errorsWhileComputingFlags", False)
    return json.dumps(data).encode()


# =================================================================== comparing ===
def counts(events: list[dict]) -> dict[str, int]:
    c: dict[str, int] = {}
    for e in events:
        if e.get("event", "").startswith("$") and e["event"] not in ("$pageview", "$screen", "$exception"):
            continue   # SDK housekeeping ($feature_flag_called, $set...)
        c[e["event"]] = c.get(e["event"], 0) + 1
    return c


def diff(before: list[dict], after: list[dict]) -> dict:
    b, a = counts(before), counts(after)
    return {"new": sorted(k for k in a if k not in b), "gone": sorted(k for k in b if k not in a),
            "changed": sorted(f"{k} ({b[k]}→{a[k]})" for k in a if k in b and a[k] != b[k])}


def describe(events: list[dict], limit: int = 60) -> str:
    if not events:
        return ("no PostHog events seen. Is the app sending them through the device's proxy (Android/iOS) "
                "or the web device? Self-hosted? Set INFINITEBUILD_POSTHOG_HOSTS.")
    lines = [f"{len(events)} PostHog events (mode: {mode()}; "
             f"{'kept on this computer' if mode() == 'hold' else 'also sent to PostHog'}):"]
    for e in events[-limit:]:
        props = {k: v for k, v in (e.get("properties") or {}).items() if not str(k).startswith("$")}
        p = json.dumps(props, default=str)
        lines.append(f"  {time.strftime('%H:%M:%S', time.localtime(e['ts']))} {e['device']}  {e['event']}"
                     + (f"  {p[:240]}" if props else ""))
    return "\n".join(lines)


def matches(e: dict, want: dict) -> bool:
    props = e.get("properties") or {}
    for k, v in (want or {}).items():
        if k not in props:
            return False
        got = props[k]
        if isinstance(v, (int, float)) and isinstance(got, (int, float)):
            if abs(float(v) - float(got)) > 1e-9:
                return False
        elif str(got) != str(v):
            return False
    return True
