"""Lean mode: make each Android device use as little RAM and disk as possible.

Where the savings come from (redroid / Docker backend):
  * Disk: every device shares ONE read-only base image; a device only stores the
    files it changes (copy-on-write). `ephemeral` keeps even that in RAM -> 0 disk.
  * Shared memory: Android's system libraries and boot classes are loaded from the
    shared image files, so the Linux page cache holds ONE copy for all devices.
  * Android Go mode (ro.config.low_ram): fewer background services, smaller caches.
  * Memory caps: a soft reservation + hard limit per container.
  * Debloat: apps a test device never needs are disabled at boot.
  * Cached-app freezer: background apps stop using CPU.
  * Pause: idle devices are frozen (0 CPU) and resumed in about a second.
"""
from __future__ import annotations

from .device import AdbError, Device, run

# Apps a test device doesn't need. Only those present are touched; core
# providers, the launcher, settings, system UI, WebView and GMS are left alone.
DEBLOAT = [
    "com.android.email", "com.android.calendar", "com.android.deskclock", "com.android.gallery3d",
    "com.android.music", "com.android.musicfx", "com.android.quicksearchbox", "com.android.camera2",
    "com.android.messaging", "com.android.calculator2", "com.android.soundrecorder",
    "com.android.wallpaper.livepicker", "com.android.wallpapercropper", "com.android.dreams.basic",
    "com.android.dreams.phototable", "com.android.egg", "com.android.htmlviewer",
    "com.android.bookmarkprovider", "com.android.traceur", "com.android.calllogbackup",
    "com.android.backupconfirm", "com.android.onetimeinitializer", "com.android.printspooler",
    "com.android.bips", "com.android.printservice.recommendation", "com.android.stk",
    "com.android.emergency", "com.android.cellbroadcastreceiver", "com.android.managedprovisioning",
    "com.android.vpndialogs", "com.android.hotspot2.osulogin", "com.android.dynsystem",
    "com.google.android.apps.wellbeing", "com.google.android.youtube", "com.google.android.apps.maps",
    "com.google.android.apps.photos", "com.google.android.music", "com.google.android.videos",
    "com.google.android.apps.docs", "com.google.android.gm", "com.google.android.feedback",
    "com.google.android.apps.tachyon", "com.google.android.googlequicksearchbox",
]

# Boot properties passed to the container (read once at boot).
LEAN_BOOT_PROPS = [
    "ro.config.low_ram=true",            # Android Go behaviour
    "ro.config.avoid_gfx_accel=true",    # no hardware-accelerated window effects
    "persist.sys.purgeable_assets=1",
    "ro.lmk.use_minfree_levels=true",    # kill cached apps earlier under pressure
]

LEAN_SETTINGS = (
    "settings put global cached_apps_freezer enabled; "
    "settings put global wifi_scan_always_enabled 0; "
    "settings put global ble_scan_always_enabled 0; "
    "settings put global network_recommendations_enabled 0; "
    "settings put global auto_time 0; "
    "settings put secure location_mode 3; "            # keep GPS so location tests work
    "settings put global app_standby_enabled 1; "
    "settings put global adaptive_battery_management_enabled 0; "
    # no animations: each one is dozens of frames drawn in software (CPU); tests also get faster and steadier
    "settings put global window_animation_scale 0; "
    "settings put global transition_animation_scale 0; "
    "settings put global animator_duration_scale 0"
)


async def apply_lean(dev: Device) -> int:
    """Runtime part of lean mode. Returns how many apps were disabled."""
    from .realdev import info
    if (await info(dev)).get("real"):
        return 0  # never debloat someone's real phone
    await dev.shell(LEAN_SETTINGS, timeout=30)
    installed = await dev.shell("pm list packages", timeout=30)
    present = [p for p in DEBLOAT if f"package:{p}\n" in installed + "\n"]
    n = 0
    for i in range(0, len(present), 10):
        chunk = present[i:i + 10]
        await dev.shell("; ".join(f"pm disable-user --user 0 {p} >/dev/null 2>&1" for p in chunk), timeout=60)
        n += len(chunk)
    await dev.shell("am kill-all", timeout=15)
    return n


# ----------------------------------------------------------- measurement ---
def _mb(text: str) -> float:
    text = text.strip()
    units = {"b": 1 / 2**20, "kib": 1 / 1024, "kb": 1 / 1000, "mib": 1, "mb": 1, "gib": 1024,
             "gb": 1000, "tib": 2**20, "tb": 10**6}
    num = "".join(c for c in text if c.isdigit() or c == ".")
    unit = text[len(num):].strip().lower() or "b"
    return round(float(num or 0) * units.get(unit, 1), 1)


async def usage() -> dict:
    """Real RAM and disk per device, measured from Docker (redroid backend)."""
    from .backends import PREFIX

    stats = (await run("docker", "stats", "--no-stream", "--format",
                       "{{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}", timeout=60)).decode()
    sizes = (await run("docker", "ps", "-a", "-s", "--filter", f"name={PREFIX}",
                       "--format", "{{.Names}}\t{{.Size}}\t{{.State}}", timeout=60)).decode()
    rows: dict[str, dict] = {}
    for line in sizes.splitlines():
        name, size, state = (line.split("\t") + ["", "", ""])[:3]
        own = size.split("(")[0]
        rows[name] = {"name": name, "state": state, "disk_own_mb": _mb(own)}
    for line in stats.splitlines():
        name, mem, cpu = (line.split("\t") + ["", "", ""])[:3]
        if name in rows:
            rows[name]["ram_mb"] = _mb(mem.split("/")[0])
            rows[name]["cpu_pct"] = float(cpu.rstrip("%") or 0)
    devs = list(rows.values())
    running = [d for d in devs if d.get("ram_mb")]
    shared = 0.0
    try:
        img = (await run("docker", "image", "inspect", "-f", "{{.Size}}",
                         devs[0]["name"] if False else _base_image(), timeout=30)).decode().strip()
        shared = round(int(img) / 2**20, 1)
    except (AdbError, ValueError, IndexError):
        pass
    return {
        "devices": len(devs), "running": len(running),
        "ram_total_mb": round(sum(d["ram_mb"] for d in running), 1),
        "ram_avg_mb": round(sum(d["ram_mb"] for d in running) / len(running), 1) if running else 0,
        "disk_own_total_mb": round(sum(d["disk_own_mb"] for d in devs), 1),
        "shared_base_image_mb": shared,
        "per_device": sorted(devs, key=lambda d: d["name"]),
    }


def _base_image() -> str:
    from .images import default_image
    return default_image()
