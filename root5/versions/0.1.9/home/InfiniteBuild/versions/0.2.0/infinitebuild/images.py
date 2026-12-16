"""Build Android images with Google Play services (GMS) for the redroid backend,
verify them, and make them the fleet default.

    infinitebuild build-image --gapps                    # Android 13 + MindTheGapps
    infinitebuild build-image --gapps --android 11.0.0 --arm-translation   # x86 host, ARM-only apps

Uses redroid-script (github.com/ayasa520/redroid-script), which injects GApps into
a stock redroid image without recompiling Android. On top of that we bake in the
boot properties that switch off Google's setup wizard, then boot one device to
prove Play services is installed, running, and has checked in with Google
(the check-in is what FCM push tokens depend on)."""
from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .device import AdbError, Device, run

DF_HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
CONFIG = DF_HOME / "config.json"
SCRIPT_REPO = "https://github.com/ayasa520/redroid-script"
# the exact commit we reviewed and run: a new push to that repository doesn't change what runs here
SCRIPT_REF = os.environ.get("INFINITEBUILD_REDROID_SCRIPT_REF", "9b1a3478ddde4e8215c955309cfaff676ba52927")
SUPPORTED = ("8.1.0", "9.0.0", "10.0.0", "11.0.0", "12.0.0", "12.0.0_64only", "13.0.0")
GAPPS_FLAGS = {"mindthegapps": "-mtg", "litegapps": "-lg", "opengapps": "-g"}

GMS = "com.google.android.gms"
GSF = "com.google.android.gsf"


# ------------------------------------------------------------------ config ---
def load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return {}


def save_config(**values) -> dict:
    cfg = load_config()
    cfg.update(values)
    DF_HOME.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=2))
    return cfg


def default_image() -> str:
    return (os.environ.get("INFINITEBUILD_REDROID_IMAGE")
            or load_config().get("redroid_image")
            or "redroid/redroid:14.0.0-latest")


def image_slug(image: str) -> str:
    return re.sub(r"[^a-z0-9.]+", "-", image.lower()).strip("-")[:100]


# ------------------------------------------------------------ verification ---
async def gms_status(dev: Device, wait_checkin: float = 0) -> dict:
    """Is Google Play services installed, running, and checked in?"""
    st: dict = {"serial": dev.serial}
    pk = await dev.shell(f"pm list packages {GMS}; pm list packages {GSF}; pm list packages com.android.vending")
    st["play_services"] = f"package:{GMS}" in pk
    st["services_framework"] = f"package:{GSF}" in pk
    st["play_store"] = "package:com.android.vending" in pk
    if not st["play_services"]:
        st["ready_for_fcm"] = False
        st["note"] = "Google Play services is not installed on this image"
        return st
    ver = await dev.shell(f"dumpsys package {GMS} | grep -m1 versionName")
    st["version"] = ver.split("=", 1)[-1].strip() or None
    st["running"] = bool((await dev.shell(f"pidof {GMS}.persistent || pidof {GMS}")).strip())

    deadline = asyncio.get_event_loop().time() + wait_checkin
    android_id = None
    while True:
        android_id = await _gsf_android_id(dev)
        if android_id or asyncio.get_event_loop().time() >= deadline:
            break
        await asyncio.sleep(5)
    st["gsf_id"] = android_id
    st["checked_in"] = bool(android_id)
    st["ready_for_fcm"] = st["running"] and st["checked_in"]
    if not st["checked_in"]:
        st["note"] = ("Play services is installed but has not checked in with Google yet "
                      "(needs internet; first check-in can take a few minutes)")
    return st


async def _gsf_android_id(dev: Device) -> str | None:
    """The GSF id: proof of Google check-in, and the id to register an uncertified device."""
    out = await dev.shell(
        "content query --uri content://com.google.android.gsf.gservices "
        "--where \"name='android_id'\" 2>/dev/null")
    m = re.search(r"value=(\d+)", out)
    if not m:
        try:
            await dev.adb("root", timeout=20)
        except AdbError:
            pass
        out = await dev.shell(
            "sqlite3 /data/data/com.google.android.gsf/databases/gservices.db "
            "\"select value from main where name='android_id';\" 2>/dev/null")
        m = re.search(r"(\d{6,})", out)
    if not m or m.group(1) == "0":
        return None
    return m.group(1)


# ----------------------------------------------------------------- build ---
def _need(binary: str, hint: str) -> None:
    if not shutil.which(binary):
        raise RuntimeError(f"'{binary}' is not installed. {hint}")


def _images() -> set[str]:
    out = subprocess.run(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"],
                         capture_output=True, text=True, check=True).stdout
    return {l.strip() for l in out.splitlines() if l.strip() and "<none>" not in l}


def _stream(cmd: list[str], cwd: Path, log) -> None:
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert proc.stdout
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            log("   " + line[-200:])
    if proc.wait() != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}")


def _pick_built_tag(before: set[str], after: set[str], android: str) -> str:
    new = sorted(after - before)
    for cands in ([t for t in new if android in t and "gapps" in t.lower()],
                  [t for t in new if android in t],
                  [t for t in after if t.startswith(f"redroid/redroid:{android}-") and "gapps" in t.lower()]):
        if cands:
            return cands[-1]
    raise RuntimeError("redroid-script finished but no new image was found "
                       f"(new tags: {new or 'none'}); check its output above")


async def build_gapps_image(android: str = "13.0.0", gapps: str = "mindthegapps",
                            arm_translation: bool | None = None, verify: bool = True,
                            make_default: bool = True, log=print) -> dict:
    if android not in SUPPORTED:
        raise ValueError(f"android must be one of {', '.join(SUPPORTED)} (redroid-script limit)")
    if gapps not in GAPPS_FLAGS:
        raise ValueError(f"gapps must be one of {', '.join(GAPPS_FLAGS)}")
    x86 = platform.machine().lower() in ("x86_64", "amd64")
    if arm_translation is None:
        arm_translation = False
    if arm_translation and not x86:
        log("!! ARM translation is only for x86 hosts; this host is ARM, apps already run natively. Skipping.")
        arm_translation = False
    if arm_translation and android != "11.0.0":
        log("!! libndk ARM translation is only known to work on Android 11; switching to 11.0.0")
        android = "11.0.0"

    for b, hint in (("docker", "Run scripts/setup_linux.sh first."),
                    ("git", "sudo apt-get install -y git"),
                    ("lzip", "sudo apt-get install -y lzip")):
        _need(b, hint)

    # 1. redroid-script
    repo = DF_HOME / "redroid-script"
    DF_HOME.mkdir(parents=True, exist_ok=True)
    log(f"==> 1/5 getting redroid-script into {repo}")
    if not (repo / ".git").exists():
        _stream(["git", "init", "-q", str(repo)], DF_HOME, log)
        _stream(["git", "remote", "add", "origin", SCRIPT_REPO], repo, log)
    _stream(["git", "fetch", "-q", "--depth", "1", "origin", SCRIPT_REF], repo, log)
    _stream(["git", "checkout", "-q", "--force", "--detach", "FETCH_HEAD"], repo, log)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    if head != SCRIPT_REF:
        raise RuntimeError(f"redroid-script is at {head[:12]}, not the pinned {SCRIPT_REF[:12]}; not running it")
    if (repo / "requirements.txt").exists():
        _stream(["python3", "-m", "pip", "install", "-q", "--break-system-packages", "-r",
                 "requirements.txt"], repo, log)

    # 2. inject GApps
    flags = [GAPPS_FLAGS[gapps]] + (["-n"] if arm_translation else [])
    log(f"==> 2/5 building Android {android} + {gapps}{' + ARM translation' if arm_translation else ''} "
        "(downloads ~1 GB, takes a while)")
    before = _images()
    _stream(["python3", "redroid.py", "-a", android, *flags], repo, log)
    built = _pick_built_tag(before, _images(), android)
    log(f"    built {built}")

    # 3. bake in boot properties: no setup wizard, ARM bridge if requested
    props = ["androidboot.hardware=redroid", "ro.setupwizard.mode=DISABLED"]
    if arm_translation:
        props += ["ro.product.cpu.abilist=x86_64,arm64-v8a,x86,armeabi-v7a,armeabi",
                  "ro.product.cpu.abilist64=x86_64,arm64-v8a",
                  "ro.product.cpu.abilist32=x86,armeabi-v7a,armeabi",
                  "ro.dalvik.vm.isa.arm=x86", "ro.dalvik.vm.isa.arm64=x86_64",
                  "ro.enable.native.bridge.exec=1", "ro.dalvik.vm.native.bridge=libndk_translation.so",
                  "ro.ndk_translation.version=0.2.3"]
    tag = f"infinitebuild/redroid-gapps:{android}{'-arm' if arm_translation else ''}"
    log(f"==> 3/5 tagging {tag} with the setup wizard switched off")
    work = Path(tempfile.mkdtemp(prefix="df-gapps-"))
    (work / "Dockerfile").write_text(
        f"FROM {built}\nLABEL infinitebuild.gapps={gapps} infinitebuild.android={android}\n"
        f"ENTRYPOINT {json.dumps(['/init', *props])}\n")
    await run("docker", "build", "-t", tag, str(work), timeout=600)

    result: dict = {"image": tag, "android": android, "gapps": gapps, "base": built}

    # 4. verify on a real boot
    if verify:
        log("==> 4/5 booting a test device to verify Google Play services (first boot is slow)")
        result["verify"] = await verify_image(tag, log)
    else:
        log("==> 4/5 skipped verification")

    # 5. default
    if make_default:
        save_config(redroid_image=tag)
        log(f"==> 5/5 {tag} is now the default image for every redroid device "
            "(phones, tablets, POS and Sunmi profiles)")
    return result


async def verify_image(image: str, log=print, keep: bool = False) -> dict:
    from .backends import PREFIX, RedroidBackend

    b = RedroidBackend(image=image)
    idx = 990
    serial = None
    try:
        b.boot_timeout = 900
        serial = await b.start(idx, "phone", image=image)
        dev = Device(serial)
        st = await gms_status(dev, wait_checkin=240)
        wizard = await dev.shell("dumpsys window | grep -m1 mCurrentFocus")
        st["setup_wizard_showing"] = "setupwizard" in wizard.lower()
        ok = st["play_services"] and st.get("running") and not st["setup_wizard_showing"]
        log(f"    Play services: {'installed ' + (st.get('version') or '') if st['play_services'] else 'MISSING'}")
        log(f"    running: {st.get('running')}   checked in with Google: {st.get('checked_in')}")
        log(f"    setup wizard skipped: {not st['setup_wizard_showing']}")
        if st.get("gsf_id"):
            log(f"    GSF id {st['gsf_id']} (needed only if you want to sign in to the Play Store: "
                "register it at https://www.google.com/android/uncertified )")
        if not st.get("checked_in"):
            log("    !! not checked in yet. Usually means no internet from the container, or it needs more time.")
        st["passed"] = bool(ok)
        log(f"    verdict: {'PASS' if ok else 'FAIL'}" + ("" if st.get("checked_in") else " (check-in pending)"))
        return st
    finally:
        if not keep:
            await run("docker", "rm", "-f", f"{PREFIX}{idx:03d}", check=False)
            if serial:
                await run(os.environ.get("INFINITEBUILD_ADB", "adb"), "disconnect", serial, check=False)
