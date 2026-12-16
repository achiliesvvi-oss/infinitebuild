"""Built-in API capture: proxy every device through mitmproxy, read and report the calls."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
from collections import defaultdict
from pathlib import Path

from .device import AdbError, Device
from .fleet import gather_limited
from .mitm_addon import FLOWS, NET_DIR, PORTS

BASE_PORT = int(os.environ.get("INFINITEBUILD_PROXY_PORT", 8100))
CA_PEM = Path.home() / ".mitmproxy" / "mitmproxy-ca-cert.pem"
PIDFILE = NET_DIR / "mitmdump.pid"


def _venv_bin(venv: Path, name: str) -> Path:
    from .plat import venv_bin
    return venv_bin(venv, name)


def mitmdump_bin() -> str | None:
    """mitmproxy lives in its own environment (its pinned libraries clash with mcp's)."""
    for c in (os.environ.get("INFINITEBUILD_MITMDUMP"), shutil.which("mitmdump"),
              str(_venv_bin(Path.home() / ".infinitebuild-mitm", "mitmdump"))):
        if c and Path(c).exists():
            return c
    return None

# Installs the CA as a SYSTEM cert on a rooted device (redroid, AVD google_apis images).
# Android 14+ reads CAs from the conscrypt APEX, so we bind-mount over it in zygote
# and every running app's mount namespace (same technique HTTP Toolkit uses).
_CA_SCRIPT = r"""
set -e
SRC=/data/local/tmp/df-ca
mkdir -p $SRC
if [ -d /apex/com.android.conscrypt/cacerts ]; then cp /apex/com.android.conscrypt/cacerts/* $SRC/ 2>/dev/null || true
else cp /system/etc/security/cacerts/* $SRC/ 2>/dev/null || true; fi
cp /data/local/tmp/{h}.0 $SRC/{h}.0
mkdir -p /data/misc/user/0/cacerts-added && cp $SRC/{h}.0 /data/misc/user/0/cacerts-added/{h}.0 || true
if ! grep -q 'tmpfs /system/etc/security/cacerts' /proc/mounts; then
  mount -t tmpfs tmpfs /system/etc/security/cacerts
fi
cp $SRC/* /system/etc/security/cacerts/
chown root:root /system/etc/security/cacerts/*
chmod 644 /system/etc/security/cacerts/*
chcon u:object_r:system_file:s0 /system/etc/security/cacerts/* 2>/dev/null || true
if [ -d /apex/com.android.conscrypt/cacerts ]; then
  for Z in $(pidof zygote zygote64); do
    nsenter --mount=/proc/$Z/ns/mnt -- /bin/mount --bind /system/etc/security/cacerts /apex/com.android.conscrypt/cacerts || true
    for P in $(ps -o PID= -P $Z); do
      nsenter --mount=/proc/$P/ns/mnt -- /bin/mount --bind /system/etc/security/cacerts /apex/com.android.conscrypt/cacerts 2>/dev/null &
    done
  done
  wait
fi
echo DF_CA_OK
"""


def _cert_hash() -> str:
    return subprocess.check_output(
        ["openssl", "x509", "-inform", "PEM", "-subject_hash_old", "-noout", "-in", str(CA_PEM)],
        text=True,
    ).strip()


def _ensure_ca() -> None:
    if CA_PEM.exists():
        return
    # mitmproxy writes its CA on first start; do a short throwaway run.
    p = subprocess.Popen([mitmdump_bin() or "mitmdump", "--listen-port", "0"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    for _ in range(50):
        if CA_PEM.exists():
            break
        time.sleep(0.2)
    p.terminate()
    if not CA_PEM.exists():
        raise RuntimeError("mitmproxy did not create its CA certificate")


def proxy_running() -> bool:
    from .plat import pid_alive
    try:
        return pid_alive(int(PIDFILE.read_text()))
    except (OSError, ValueError):
        return False


def stop_proxy() -> None:
    from .plat import kill, pid_alive
    try:
        pid = int(PIDFILE.read_text())
        kill(pid)
        for _ in range(50):  # wait until the ports are released
            time.sleep(0.1)
            if not pid_alive(pid):
                break
    except (OSError, ValueError):
        pass
    PIDFILE.unlink(missing_ok=True)


def start_proxy(serials: list[str], binds: dict[str, str] | None = None) -> dict[str, int]:
    """(Re)start one mitmdump with a listening port per device. Each port listens only on the address
    its device reaches the host by (loopback for emulators, the Docker bridge for containers), never on
    every interface, so nobody else on the network can use it as a proxy."""
    mitm = mitmdump_bin()
    if not mitm:
        raise RuntimeError("mitmproxy is not installed; run the InfiniteBuild installer again "
                           "(it puts mitmproxy in ~/.infinitebuild-mitm)")
    NET_DIR.mkdir(parents=True, exist_ok=True)
    _ensure_ca()
    stop_proxy()
    prune()
    ports = {s: BASE_PORT + i for i, s in enumerate(serials)}
    PORTS.write_text(json.dumps({str(p): s for s, p in ports.items()}))
    addon = Path(__file__).with_name("mitm_addon.py")
    args = [mitm, "-q", "-s", str(addon), "--set", "connection_strategy=lazy"]
    binds = binds or {}
    for s, p in ports.items():
        ip = binds.get(s, "127.0.0.1")
        if ip in ("0.0.0.0", "::", ""):  # nosec B104 - never listen on every interface
            ip = "127.0.0.1"
        args += ["--mode", f"regular@{ip}:{p}"]
    from .plat import detached
    proc = subprocess.Popen(args, stdout=open(NET_DIR / "mitmdump.log", "ab"),
                            stderr=subprocess.STDOUT, **detached())
    PIDFILE.write_text(str(proc.pid))
    time.sleep(1.5)
    if proc.poll() is not None:
        raise RuntimeError("mitmdump exited; see " + str(NET_DIR / "mitmdump.log"))
    return ports


async def _host_ip_from_device(dev: Device) -> str:
    if (await dev.shell("getprop ro.kernel.qemu", timeout=10)).strip() == "1" or \
            (await dev.shell("getprop ro.boot.qemu", timeout=10)).strip() == "1":
        return "10.0.2.2"  # official emulator: alias for the host's loopback
    route = await dev.shell("ip route show default; ip route", timeout=10)
    m = re.search(r"default via (\d+\.\d+\.\d+\.\d+)", route)
    if not m:
        raise AdbError(f"could not find host gateway from {dev.serial}")
    return m.group(1)  # redroid: the docker bridge gateway = the host


async def install_ca(dev: Device) -> bool:
    h = _cert_hash()
    await dev.adb("root", timeout=20)
    await asyncio.sleep(1.5)
    await dev.adb("push", str(CA_PEM), f"/data/local/tmp/{h}.0", timeout=30)
    out = await dev.shell(_CA_SCRIPT.replace("{h}", h), timeout=60)
    return "DF_CA_OK" in out


async def attach(dev: Device, port: int, host: str | None = None) -> str:
    from .realdev import guard
    await guard(dev, "routing its network through the capture proxy")
    host = host or await _host_ip_from_device(dev)
    try:
        ca = await install_ca(dev)
    except AdbError:
        ca = False
    await dev.shell(f"settings put global http_proxy {host}:{port}")
    return f"{dev.serial} -> {host}:{port} (CA {'installed' if ca else 'NOT installed: device not rooted'})"


async def detach(dev: Device) -> None:
    await dev.shell("settings put global http_proxy :0")


async def start(devs: list[Device]) -> list[str]:
    from .fleet import serials as all_serials

    everyone = await all_serials()  # stable port per device across calls
    hosts = dict(zip([d.serial for d in devs], await asyncio.gather(*(_host_ip_from_device(d) for d in devs))))
    # emulators reach the host's loopback as 10.0.2.2; containers reach it at the bridge gateway
    binds = {s: ("127.0.0.1" if h == "10.0.2.2" else h) for s, h in hosts.items()}
    ports = start_proxy(everyone, binds)
    results = await gather_limited((attach(d, ports[d.serial], hosts[d.serial]) for d in devs), 20)
    return [r if isinstance(r, str) else f"error: {r}" for r in results]


async def stop(devs: list[Device]) -> None:
    await gather_limited((detach(d) for d in devs), 30)
    stop_proxy()


# ------------------------------------------------------------- reading ---
def read_flows(device: str | None = None, since: float = 0, contains: str | None = None,
               status_min: int | None = None, limit: int = 0) -> list[dict]:
    if not FLOWS.exists():
        return []
    out = []
    with open(FLOWS) as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r["ts"] < since or (device and r["device"] != device):
                continue
            if contains and contains.lower() not in r["url"].lower():
                continue
            if status_min is not None and not (r["error"] or (r["status"] or 0) >= status_min):
                continue
            out.append(r)
            from .dlp import check_traffic
            check_traffic(r)
    return out[-limit:] if limit else out


def get_flow(flow_id: str) -> dict | None:
    if not FLOWS.exists():
        return None
    with open(FLOWS) as f:
        for line in f:
            if f'"id": "{flow_id}"' in line:
                return json.loads(line)
    return None


def prune(days: float | None = None) -> int:
    """Captured API traffic (request and response bodies) is kept INFINITEBUILD_CAPTURE_DAYS days (7)."""
    days = float(os.environ.get("INFINITEBUILD_CAPTURE_DAYS", "7")) if days is None else days
    if not FLOWS.exists():
        return 0
    cutoff = time.time() - days * 86400
    try:
        from . import posthog
        posthog.prune(days)
    except Exception:  # noqa: BLE001
        pass
    keep, dropped = [], 0
    with open(FLOWS) as f:
        for line in f:
            try:
                if json.loads(line).get("ts", 0) < cutoff:
                    dropped += 1
                    continue
            except ValueError:
                pass
            keep.append(line)
    if dropped:
        tmp = FLOWS.with_suffix(".tmp")
        tmp.write_text("".join(keep))
        tmp.replace(FLOWS)
    try:
        FLOWS.chmod(0o600)
    except OSError:
        pass
    return dropped


def clear() -> None:
    FLOWS.unlink(missing_ok=True)


_ID = re.compile(r"/(\d+|[0-9a-f]{8}-[0-9a-f-]{27,}|[0-9a-f]{16,}|[A-Za-z0-9_-]{20,})(?=/|$)")


def endpoint(r: dict) -> str:
    return f"{r['method']} {r['host']}{_ID.sub('/:id', r['path'])}"


def report(flows: list[dict]) -> dict:
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in flows:
        groups[endpoint(r)].append(r)
    rows = []
    for ep, rs in groups.items():
        ms = sorted(r["ms"] for r in rs)
        errors = [r for r in rs if r["error"] or (r["status"] or 0) >= 400]
        rows.append({
            "endpoint": ep, "calls": len(rs), "errors": len(errors),
            "error_rate": round(len(errors) / len(rs), 3),
            "p50_ms": ms[len(ms) // 2], "p95_ms": ms[min(len(ms) - 1, int(len(ms) * 0.95))],
            "statuses": dict(sorted(_count(str(r["status"] or r["error"] or "?") for r in rs).items())),
            "devices": len({r["device"] for r in rs}),
            "example_error_id": errors[-1]["id"] if errors else None,
        })
    rows.sort(key=lambda x: (-x["errors"], -x["calls"]))
    return {
        "calls": len(flows),
        "errors": sum(r["errors"] for r in rows),
        "devices": len({r["device"] for r in flows}),
        "endpoints": rows,
    }


def _count(items):
    d: dict[str, int] = defaultdict(int)
    for i in items:
        d[i] += 1
    return d


def format_report(rep: dict, top: int = 40) -> str:
    lines = [f"{rep['calls']} calls, {rep['errors']} errors, {rep['devices']} devices, "
             f"{len(rep['endpoints'])} endpoints"]
    for e in rep["endpoints"][:top]:
        lines.append(f"  {e['endpoint']}  calls={e['calls']} err={e['errors']} "
                     f"p50={e['p50_ms']}ms p95={e['p95_ms']}ms {e['statuses']}"
                     + (f" e.g. {e['example_error_id']}" if e["example_error_id"] else ""))
    return "\n".join(lines)


# ------------------------------------------------- conditions + mocks ---
from .mitm_addon import CONDITIONS, MOCKS  # noqa: E402

PRESETS = {
    "good": {},
    "wifi": {"latency_ms": 20, "kbps": 30000},
    "4g": {"latency_ms": 60, "jitter_ms": 20, "kbps": 9000},
    "3g": {"latency_ms": 250, "jitter_ms": 80, "kbps": 750},
    "slow3g": {"latency_ms": 600, "jitter_ms": 200, "kbps": 300, "loss": 0.02},
    "edge": {"latency_ms": 900, "jitter_ms": 300, "kbps": 120, "loss": 0.05},
    "flaky": {"latency_ms": 300, "jitter_ms": 250, "kbps": 2000, "loss": 0.15},
    "offline": {"offline": True},
}


def _load(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def set_conditions(serials: list[str] | None, preset: str | None = None, **custom) -> dict:
    """serials=None means every device. preset from PRESETS, or custom latency_ms/kbps/loss/offline."""
    NET_DIR.mkdir(parents=True, exist_ok=True)
    conds = _load(CONDITIONS, {})
    if preset and preset not in PRESETS:
        raise ValueError(f"unknown preset '{preset}', choose from {', '.join(PRESETS)}")
    value = dict(PRESETS.get(preset or "good", {}))
    value.update({k: v for k, v in custom.items() if v is not None})
    for key in (serials or ["all"]):
        if value:
            conds[key] = value
        else:
            conds.pop(key, None)
    CONDITIONS.write_text(json.dumps(conds, indent=1))
    return conds


def check_pattern(match: str) -> None:
    """Mock patterns run on every request in the shared proxy: keep them short and without the nested
    repeats that make a regex take forever."""
    if not isinstance(match, str) or len(match) > 300:
        raise ValueError("mock pattern: at most 300 characters")
    if re.search(r"\([^)]*[+*][^)]*\)[+*{]", match):
        raise ValueError("mock pattern: nested repeats like (a+)+ aren't allowed (they can hang the proxy)")
    re.compile(match)


def add_mock(match: str, status: int = 200, body=None, method: str | None = None,
             device: str = "all", headers: dict | None = None, delay_ms: int = 0,
             times: int = 0) -> dict:
    check_pattern(match)
    NET_DIR.mkdir(parents=True, exist_ok=True)
    mocks = _load(MOCKS, [])
    m = {"id": f"m{int(time.time() * 1000) % 10**8}", "match": match, "status": status,
         "body": body if body is not None else "", "method": method, "device": device,
         "headers": headers or {}, "delay_ms": delay_ms, "times": times}
    mocks.append(m)
    MOCKS.write_text(json.dumps(mocks, indent=1))
    return m


PAYMENT_PROVIDERS = {
    # provider: (URL regex of the "take the payment" call, {outcome: (status, body)})
    "stripe": (r"api\.stripe\.com/v1/(payment_intents(/[^/]+/confirm)?|terminal/readers/[^/]+/process_payment_intent)$", {
        "declined": (402, {"error": {"type": "card_error", "code": "card_declined", "decline_code": "generic_decline",
                                     "message": "Your card was declined."}}),
        "insufficient_funds": (402, {"error": {"type": "card_error", "code": "card_declined",
                                               "decline_code": "insufficient_funds", "message": "Your card has insufficient funds."}}),
        "expired_card": (402, {"error": {"type": "card_error", "code": "expired_card", "message": "Your card has expired."}}),
        "server_error": (500, {"error": {"type": "api_error", "message": "An error occurred with our connection to Stripe."}}),
    }),
    "sumup": (r"api\.sumup\.com/v0\.1/(checkouts(/[^/]+)?|me/transactions)$", {
        "declined": (402, {"error_code": "TRANSACTION_DECLINED", "message": "The transaction was declined"}),
        "insufficient_funds": (402, {"error_code": "INSUFFICIENT_FUNDS", "message": "Insufficient funds"}),
        "server_error": (500, {"error_code": "INTERNAL_ERROR", "message": "Internal error"}),
    }),
    "adyen": (r"(checkout|terminal-api)[\w.-]*adyen(payments)?\.com/.*(payments|sync)$", {
        "declined": (200, {"resultCode": "Refused", "refusalReason": "Refused", "refusalReasonCode": "2"}),
        "insufficient_funds": (200, {"resultCode": "Refused", "refusalReason": "Not enough balance", "refusalReasonCode": "12"}),
        "server_error": (500, {"status": 500, "errorCode": "905", "message": "Payment details are not supported"}),
    }),
    "square": (r"connect\.squareup(sandbox)?\.com/v2/(payments|terminals/checkouts)$", {
        "declined": (402, {"errors": [{"category": "PAYMENT_METHOD_ERROR", "code": "GENERIC_DECLINE"}]}),
        "insufficient_funds": (402, {"errors": [{"category": "PAYMENT_METHOD_ERROR", "code": "INSUFFICIENT_FUNDS"}]}),
        "server_error": (500, {"errors": [{"category": "API_ERROR", "code": "INTERNAL_SERVER_ERROR"}]}),
    }),
}


def payment_outcome(provider: str, outcome: str, device: str = "all", custom_match: str | None = None) -> list[dict]:
    """Make the next card payments come back approved / declined / insufficient_funds / expired_card /
    server_error / timeout. 'approved' removes the payment mocks (the real sandbox answers).
    provider 'custom' + custom_match (URL regex) works for any other payment API (outcomes: declined, server_error, timeout)."""
    for m in list_mocks():
        if m.get("tag") == "payment" and m.get("device") in (device, "all"):
            remove_mock(m["id"])
    if outcome == "approved":
        return []
    if provider == "custom":
        if not custom_match:
            raise ValueError("provider 'custom' needs custom_match (a URL regex)")
        match, table = custom_match, {"declined": (402, {"error": "card_declined"}), "server_error": (500, {"error": "server_error"})}
    else:
        if provider not in PAYMENT_PROVIDERS:
            raise ValueError(f"unknown provider '{provider}': {', '.join(PAYMENT_PROVIDERS)}, custom")
        match, table = PAYMENT_PROVIDERS[provider]
    if outcome == "timeout":
        status, body, delay = 504, {"error": "gateway timeout"}, 30000
    else:
        if outcome not in table:
            raise ValueError(f"{provider} outcomes: approved, timeout, {', '.join(table)}")
        (status, body), delay = table[outcome], 0
    m = add_mock(match, status, body, None, device, None, delay)
    mocks = list_mocks()
    for x in mocks:
        if x["id"] == m["id"]:
            x["tag"] = "payment"
    MOCKS.write_text(json.dumps(mocks, indent=1))
    return [m]


def list_mocks() -> list[dict]:
    return _load(MOCKS, [])


def remove_mock(mock_id: str | None = None) -> int:
    mocks = _load(MOCKS, [])
    keep = [m for m in mocks if mock_id and m["id"] != mock_id]
    MOCKS.write_text(json.dumps(keep, indent=1))
    return len(mocks) - len(keep)
