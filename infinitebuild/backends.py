"""Ways to start/stop many Android instances.

redroid  - Android in Docker containers on Linux. Densest option (no full VM per
           instance), best for 50-100+ instances on one big server.
avd      - The official Android Emulator, headless. Works on Linux (KVM),
           macOS (Apple Silicon / Intel) and Windows. Heavier per instance.
"""
from __future__ import annotations

import asyncio
import re
import os
import shutil
from pathlib import Path

from .device import ADB, AdbError, Device, run
from .fleet import gather_limited
from .lean import LEAN_BOOT_PROPS

PREFIX = "infinitebuild-"



def _detached() -> dict:
    from .plat import detached
    return detached()

class RedroidBackend:
    name = "redroid"

    def __init__(
        self,
        image: str | None = None,
        base_port: int = 5600,
        width: int = 720,
        height: int = 1280,
        dpi: int = 320,
        cpus: str = "2",
        memory: str | None = None,
        gpu: str = "guest",
        lean: bool | None = None,
        ephemeral: bool | None = None,
    ):
        from .images import default_image

        self.image, self.base_port = image or default_image(), base_port
        self.boot_timeout = 300
        self.width, self.height, self.dpi = width, height, dpi
        from .images import load_config

        cfg = load_config()
        self.lean = cfg.get("lean", True) if lean is None else lean          # lean is the default
        self.ephemeral = cfg.get("ephemeral", False) if ephemeral is None else ephemeral
        self.cpus, self.gpu = (cpus if not self.lean else cfg.get("cpus", "1")), gpu
        self.memory = memory or cfg.get("memory", "1g" if self.lean else "2g")

    def _lean_docker_args(self) -> list[str]:
        args = []
        if self.lean:
            # soft reservation: under host pressure the kernel reclaims down to this first
            m = self.memory.lower().rstrip("b")
            mem_mb = float(m[:-1]) * (1024 if m.endswith("g") else 1) if m[-1] in "gm" else float(m) / 2**20
            args += ["--memory-reservation", f"{int(mem_mb * 0.6)}m",
                     "--memory-swap", f"{int(mem_mb * 2)}m",   # lets idle pages go to (z)swap
                     "--log-driver", "none"]                    # Android logs live in logcat anyway
        if self.ephemeral:
            args += ["--tmpfs", "/data:rw,size=6g"]             # device data in RAM: zero disk, gone on stop
        return args

    async def pause(self, serials: list[str]) -> int:
        """Freeze devices (0 CPU). Their memory becomes cold and is reclaimed/compressed first."""
        names = [self.container_for(s) for s in serials if s.startswith("127.0.0.1:")]
        if names:
            await run("docker", "pause", *names, check=False, timeout=60)
            _paused_update(add=[s for s in serials if s.startswith("127.0.0.1:")])
        return len(names)

    async def resume(self, serials: list[str] | None = None) -> int:
        if serials is None:
            out = (await run("docker", "ps", "--filter", f"name={PREFIX}", "--filter", "status=paused",
                             "--format", "{{.Names}}")).decode().split()
        else:
            out = [self.container_for(s) for s in serials if s.startswith("127.0.0.1:")]
        if out:
            await run("docker", "unpause", *out, check=False, timeout=60)
        _paused_update(remove=serials)  # None = clear all
        return len(out)

    def _check(self) -> None:
        if not shutil.which("docker"):
            raise AdbError("docker is not installed (run scripts/setup_linux.sh)")

    async def start(self, i: int, profile: str = "phone", image: str | None = None) -> str:
        from .profiles import ANDROID, SUNMI

        w, h, dpi = ANDROID.get(profile, (self.width, self.height, self.dpi))
        if image is None:
            image = await build_sunmi_image(self.image, profile) if profile in SUNMI else self.image
        name, port = f"{PREFIX}{i:03d}", self.base_port + i
        await run("docker", "rm", "-f", name, check=False)
        await run(
            "docker", "run", "-d", "--privileged", "--name", name,
            "--restart", "unless-stopped",
            "--label", f"infinitebuild.profile={profile}",
            "-p", f"127.0.0.1:{port}:5555",
            "--cpus", self.cpus, "--memory", self.memory,
            *self._lean_docker_args(),
            image,
            f"androidboot.redroid_width={w}",
            f"androidboot.redroid_height={h}",
            f"androidboot.redroid_dpi={dpi}",
            f"androidboot.redroid_gpu_mode={self.gpu}",
            "androidboot.redroid_fps=30",
            *(LEAN_BOOT_PROPS if self.lean else []),
            timeout=300,
        )
        serial = f"127.0.0.1:{port}"
        for _ in range(90):  # adbd inside the container comes up a few seconds after start
            out = (await run(ADB, "connect", serial, check=False, timeout=10)).decode()
            if "connected" in out and "cannot" not in out:
                break
            await asyncio.sleep(2)
        dev = Device(serial)
        await dev.wait_booted(self.boot_timeout)
        await dev.enable_dev_mode()
        if self.lean:
            from .lean import apply_lean
            await apply_lean(dev)
        return serial

    async def up(self, count: int, start_index: int = 0, parallel: int = 10,
                 profile: str = "phone", image: str | None = None) -> list:
        self._check()
        if start_index < 0:
            start_index = await self.next_index()
        return await gather_limited(
            (self.start(i, profile, image) for i in range(start_index, start_index + count)), parallel
        )

    async def next_index(self) -> int:
        names = (await run("docker", "ps", "-a", "--filter", f"name={PREFIX}",
                           "--format", "{{.Names}}")).decode().split()
        used = [int(n.removeprefix(PREFIX)) for n in names if n.removeprefix(PREFIX).isdigit()]
        return max(used) + 1 if used else 0

    def container_for(self, serial: str) -> str:
        return f"{PREFIX}{int(serial.rsplit(':', 1)[1]) - self.base_port:03d}"

    async def save_state(self, serial: str, name: str) -> str:
        """Freeze a device's whole state (logged-in app, data) into an image."""
        tag = f"infinitebuild-state:{name}"
        await run("docker", "commit", self.container_for(serial), tag, timeout=600)
        return tag

    async def load_state(self, serial: str, name: str) -> str:
        cname = self.container_for(serial)
        i = int(cname.removeprefix(PREFIX))
        prof = (await run("docker", "inspect", "-f",
                          '{{index .Config.Labels "infinitebuild.profile"}}', cname,
                          check=False)).decode().strip() or "phone"
        await run(ADB, "disconnect", serial, check=False)
        return await self.start(i, prof, image=f"infinitebuild-state:{name}")

    async def down(self) -> int:
        self._check()
        out = (await run("docker", "ps", "-a", "--filter", f"name={PREFIX}",
                         "--format", "{{.Names}}")).decode().split()
        for name in out:
            port = self.base_port + int(name.removeprefix(PREFIX))
            await run(ADB, "disconnect", f"127.0.0.1:{port}", check=False)
        if out:
            await run("docker", "rm", "-f", *out, timeout=300)
        return len(out)


def _paused_update(add: list[str] | None = None, remove: list[str] | None = None) -> None:
    import json
    from .images import DF_HOME
    f = DF_HOME / "paused.json"
    try:
        cur = set(json.loads(f.read_text()))
    except (OSError, ValueError):
        cur = set()
    cur |= set(add or [])
    cur = set() if remove is None and add is None else cur - set(remove or [])
    DF_HOME.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(sorted(cur)))


async def resume_paused(serials: list[str]) -> list[str]:
    """Resume any of these that are paused (emulators and Docker devices alike)."""
    paused = paused_serials() & set(serials)
    if not paused:
        return []
    emus = [x for x in paused if x.startswith("emulator-")]
    others = [x for x in paused if not x.startswith("emulator-")]
    if emus:
        for e in emus:
            await run(ADB, "-s", e, "emu", "avd", "start", check=False, timeout=20)
        _paused_update(remove=emus)
    if others:
        try:
            await RedroidBackend().resume(others)
        except Exception:  # noqa: BLE001 - docker gone: the device is gone too
            _paused_update(remove=others)
    from .resources import set_idle_paused
    set_idle_paused(remove=list(paused))
    await asyncio.sleep(1)  # the virtual CPU needs a moment before adb answers again
    return sorted(paused)


def paused_serials() -> set[str]:
    import json
    from .images import DF_HOME
    try:
        return set(json.loads((DF_HOME / "paused.json").read_text()))
    except (OSError, ValueError):
        return set()


async def build_sunmi_image(base: str, profile: str) -> str:
    """Derive an image whose build.prop says SUNMI <model> (built once, then cached)."""
    from .profiles import SUNMI

    model = SUNMI[profile][3]
    from .images import image_slug

    tag = f"infinitebuild/redroid-{profile}:{image_slug(base)}"  # per base, so a new base (e.g. GApps) rebuilds
    if (await run("docker", "images", "-q", tag)).strip():
        return tag
    import tempfile
    work = Path(tempfile.mkdtemp(prefix="df-sunmi-"))
    cid = (await run("docker", "create", base)).decode().strip()
    try:
        await run("docker", "cp", f"{cid}:/system/build.prop", str(work / "build.prop"))
    finally:
        await run("docker", "rm", cid, check=False)
    lines = (work / "build.prop").read_text().splitlines()
    overrides = {
        "manufacturer": "SUNMI", "brand": "SUNMI", "model": model, "name": model,
        "device": model.lower().replace(" ", "_"),
    }
    out = []
    for ln in lines:
        key = ln.split("=", 1)[0]
        for field, val in overrides.items():
            if key.startswith("ro.product.") and key.endswith("." + field) or key == f"ro.product.{field}":
                ln = f"{key}={val}"
        out.append(ln)
    out += [f"ro.product.{k}={v}" for k, v in overrides.items()]
    (work / "build.prop").write_text("\n".join(out) + "\n")
    (work / "Dockerfile").write_text(f"FROM {base}\nCOPY build.prop /system/build.prop\n")
    await run("docker", "build", "-t", tag, str(work), timeout=600)
    return tag


_PREPARE_LOCK = asyncio.Lock()


class AvdBackend:
    """Headless official emulator. Create the AVD once (see README), then this
    boots N read-only copies of it in parallel."""

    name = "avd"
    FIRST_CONSOLE = 5554  # adb auto-discovers console ports 5554..5682 (64 instances)

    SNAPSHOT = "fleet-ready"

    def __init__(self, avd: str | None = None, gpu: str = "auto", memory_mb: int | None = None,
                 cores: int | None = None, lean: bool | None = None):
        from .images import load_config
        cfg = load_config()
        self.lean = cfg.get("lean", True) if lean is None else lean
        memory_mb = memory_mb or (1536 if self.lean else 2048)
        cores = cores or (1 if self.lean else 2)
        self.avd = avd or os.environ.get("INFINITEBUILD_AVD", "fleet")
        self.wanted: set[int] = set()
        self.gpu, self.memory_mb, self.cores = gpu, memory_mb, cores
        from .plat import default_sdk, sdk_tool
        sdk = default_sdk()
        self.emulator = shutil.which("emulator") or str(sdk_tool(sdk, "emulator", "emulator"))
        self.procs: dict[int, asyncio.subprocess.Process] = {}
        self.profile_of: dict[int, str] = {}

    # ---- one emulator definition (AVD) per device type ---------------------
    @staticmethod
    def avd_home() -> Path:
        return Path(os.environ.get("ANDROID_AVD_HOME") or Path.home() / ".android" / "avd")

    def avd_for(self, profile: str) -> str:
        return self.avd if profile in ("phone", "", None) else f"{self.avd}-{profile}"

    def ensure_avd(self, profile: str) -> str:
        """Create (once) an AVD for this device type by cloning the base 'fleet' AVD's
        config with the type's real screen: size, density and orientation. Android
        then runs natively at that shape, as on the real device."""
        from .profiles import ANDROID

        name = self.avd_for(profile)
        home = self.avd_home()
        if (home / f"{name}.avd" / "config.ini").exists():
            return name
        base_ini, base_dir = home / f"{self.avd}.ini", home / f"{self.avd}.avd"
        if not (base_dir / "config.ini").exists():
            raise AdbError(f"base AVD '{self.avd}' not found in {home}; run scripts/start_mac.sh once")
        if profile not in ANDROID:
            raise AdbError(f"unknown device type '{profile}'")
        w, h, dpi = ANDROID[profile]
        cfg = {}
        for line in (base_dir / "config.ini").read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
        cfg.update({
            "AvdId": name, "avd.ini.displayname": name,
            "hw.lcd.width": str(w), "hw.lcd.height": str(h), "hw.lcd.density": str(dpi),
            "hw.initialOrientation": "landscape" if w > h else "portrait",
            "skin.name": f"{w}x{h}", "skin.path": "_no_skin", "skin.dynamic": "no",
            "showDeviceFrame": "no", "hw.keyboard": "yes",
        })
        new_dir = home / f"{name}.avd"
        new_dir.mkdir(parents=True, exist_ok=True)
        (new_dir / "config.ini").write_text("\n".join(f"{k}={v}" for k, v in cfg.items()) + "\n")
        ini = base_ini.read_text() if base_ini.exists() else "avd.ini.encoding=UTF-8\ntarget=android-34\n"
        ini = re.sub(r"^path=.*$", f"path={new_dir}", ini, flags=re.M)
        ini = re.sub(r"^path\.rel=.*$", f"path.rel=avd/{name}.avd", ini, flags=re.M)
        if "path=" not in ini:
            ini += f"path={new_dir}\npath.rel=avd/{name}.avd\n"
        (home / f"{name}.ini").write_text(ini)
        return name

    def snapshot_ready(self, avd: str) -> bool:
        return (self.avd_home() / f"{avd}.avd" / "snapshots" / self.SNAPSHOT).exists()

    async def prepare(self, avd: str | None = None) -> None:
        """Cold-boot an AVD ONCE, then save a 'ready' snapshot. Every instance of it
        afterwards resumes from that snapshot in seconds instead of cold booting."""
        avd = avd or self.avd
        async with _PREPARE_LOCK:  # one cold boot at a time (they share a port)
            if self.snapshot_ready(avd):
                return
            console = 5552
            proc = await asyncio.create_subprocess_exec(
                self.emulator, "-avd", avd, "-no-window", "-no-audio", "-no-boot-anim",
                "-gpu", self.gpu, "-memory", str(self.memory_mb), "-cores", str(self.cores),
                "-ports", f"{console},{console + 1}", "-no-snapshot-load",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                **_detached(),
            )
            serial = f"emulator-{console}"
            try:
                await run(ADB, "-s", serial, "wait-for-device", timeout=600)
                dev = Device(serial)
                await dev.wait_booted(600)
                await dev.enable_dev_mode()  # baked into the snapshot every instance resumes from
                await dev.shell(
                    "settings put system screen_off_timeout 2147483647; "
                    "settings put secure lockscreen.disabled 1; input keyevent 224; wm dismiss-keyguard"
                )
                await asyncio.sleep(5)
                await run(ADB, "-s", serial, "emu", "avd", "snapshot", "save", self.SNAPSHOT, timeout=300)
            finally:
                await run(ADB, "-s", serial, "emu", "kill", check=False, timeout=30)
                try:
                    await asyncio.wait_for(proc.wait(), 60)
                except asyncio.TimeoutError:
                    proc.kill()

    # ---- slots: never reuse a port another emulator already has -------------
    async def used_indexes(self) -> set[int]:
        out = (await run(ADB, "devices", check=False, timeout=15)).decode()
        used = set(self.wanted)
        for m in re.finditer(r"^emulator-(\d+)\s", out, re.M):
            port = int(m.group(1))
            if port >= self.FIRST_CONSOLE:
                used.add((port - self.FIRST_CONSOLE) // 2)
        for m in re.finditer(r"^127\.0\.0\.1:(\d+)\s", out, re.M):  # >64 instances
            port = int(m.group(1)) - 1
            if port >= self.FIRST_CONSOLE and (port - self.FIRST_CONSOLE) % 2 == 0:
                used.add((port - self.FIRST_CONSOLE) // 2)
        return used

    async def start(self, i: int, profile: str = "phone") -> str:
        avd = self.ensure_avd(profile)
        if not self.snapshot_ready(avd):
            await self.prepare(avd)  # first device of a new type: one cold boot (~2-4 min)
        self.wanted.add(i)
        self.profile_of[i] = profile
        console = self.FIRST_CONSOLE + 2 * i
        logs = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild")) / "logs"
        logs.mkdir(mode=0o700, parents=True, exist_ok=True)
        log = open(logs / f"{PREFIX}{i:03d}.log", "wb")   # private folder, not a guessable shared /tmp name
        self.procs[i] = await asyncio.create_subprocess_exec(
            self.emulator, "-avd", avd,
            "-read-only", "-snapshot", self.SNAPSHOT, "-no-window", "-no-audio",
            "-no-boot-anim", "-no-snapshot-save", "-camera-back", "none", "-camera-front", "none",
            "-gpu", self.gpu, "-memory", str(self.memory_mb), "-cores", str(self.cores),
            "-ports", f"{console},{console + 1}",
            *(sum((["-prop", p] for p in LEAN_BOOT_PROPS), []) if self.lean else []),
            stdout=log, stderr=log, **_detached(),
        )
        if console <= 5682:
            serial = f"emulator-{console}"
        else:  # beyond adb's scan range: connect explicitly to the adb port
            serial = f"127.0.0.1:{console + 1}"
            for _ in range(60):
                await asyncio.sleep(3)
                out = (await run(ADB, "connect", serial, check=False, timeout=10)).decode()
                if "connected" in out and "cannot" not in out:
                    break
        await run(ADB, "-s", serial, "wait-for-device", timeout=300)
        dev = Device(serial)
        await dev.wait_booted()
        await dev.enable_dev_mode()
        if self.lean:
            from .lean import apply_lean
            await apply_lean(dev)
        return serial

    async def pause(self, serials: list[str]) -> int:
        """Pause emulators' virtual CPUs (0% CPU, memory kept). Resumed automatically when used."""
        avds = [s for s in serials if s.startswith("emulator-")]
        done = []
        for s in avds:
            try:
                await run(ADB, "-s", s, "emu", "avd", "stop", timeout=20)
                done.append(s)
            except Exception:  # noqa: BLE001 - already gone
                pass
        _paused_update(add=done)
        return len(done)

    async def resume(self, serials: list[str] | None = None) -> int:
        targets = sorted(paused_serials()) if serials is None else serials
        avds = [s for s in targets if s.startswith("emulator-")]
        for s in avds:
            await run(ADB, "-s", s, "emu", "avd", "start", check=False, timeout=20)
        _paused_update(remove=avds if serials is not None else None)
        return len(avds)

    async def up(self, count: int, start_index: int = 0, parallel: int = 6,
                 profile: str = "phone", image: str | None = None) -> list:
        if not Path(self.emulator).exists():
            raise AdbError(f"emulator binary not found at {self.emulator}; set ANDROID_HOME")
        from .resources import emulators_that_fit
        fit, why = emulators_that_fit(self.memory_mb, count, running=len(await self.used_indexes()))
        if fit < count:
            skipped = [RuntimeError(why)] * (count - fit)
            if fit == 0:
                return skipped
            return await self.up(fit, start_index, parallel, profile, image) + skipped
        if start_index < 0:
            used = await self.used_indexes()
            slots, i = [], 0
            while len(slots) < count:
                if i not in used:
                    slots.append(i)
                i += 1
        else:
            slots = list(range(start_index, start_index + count))
        self.wanted.update(slots)  # reserve now so parallel calls don't pick the same slot
        avd = self.ensure_avd(profile)
        if not self.snapshot_ready(avd):
            await self.prepare(avd)  # once, before starting N copies in parallel
        return await gather_limited((self.start(i, profile) for i in slots), parallel)

    async def save_state(self, serial: str, name: str) -> str:
        await run(ADB, "-s", serial, "emu", "avd", "snapshot", "save", name, timeout=300)
        return name

    async def load_state(self, serial: str, name: str) -> str:
        await run(ADB, "-s", serial, "emu", "avd", "snapshot", "load", name, timeout=300)
        return serial

    async def watchdog(self, interval: float = 30, on_event=print) -> None:
        """Restart any instance whose emulator process died or stopped answering."""
        strikes: dict[int, int] = {}
        while True:
            await asyncio.sleep(interval)
            from .resources import sleeping
            resting = paused_serials() | set(sleeping())   # paused or stopped on purpose: not "down"
            for i in sorted(self.wanted):
                proc = self.procs.get(i)
                console = self.FIRST_CONSOLE + 2 * i
                serial = f"emulator-{console}" if console <= 5682 else f"127.0.0.1:{console + 1}"
                if serial in resting:
                    strikes[i] = 0
                    continue
                dead = proc is None or proc.returncode is not None
                if not dead and not await Device(serial).booted():
                    strikes[i] = strikes.get(i, 0) + 1
                    dead = strikes[i] >= 3  # unresponsive for ~90 s
                else:
                    strikes[i] = 0
                if dead:
                    on_event(f"watchdog: instance {i} ({serial}) is down, restarting")
                    if proc and proc.returncode is None:
                        proc.kill()
                    strikes[i] = 0
                    asyncio.create_task(self._restart(i, on_event))

    async def _restart(self, i: int, on_event) -> None:
        try:
            serial = await self.start(i, self.profile_of.get(i, "phone"))
            on_event(f"watchdog: instance {i} back up as {serial}")
        except Exception as e:  # noqa: BLE001
            on_event(f"watchdog: restart of {i} failed: {e}")

    async def down(self) -> int:
        from .fleet import serials

        self.wanted.clear()
        n = 0
        for s in await serials():
            if s.startswith("emulator-") or s.startswith("127.0.0.1:5"):
                try:
                    await run(ADB, "-s", s, "emu", "kill", timeout=15)
                    n += 1
                except AdbError:
                    pass
        return n


def get_backend(name: str, **kw):
    if name == "redroid":
        return RedroidBackend(**{k: v for k, v in kw.items() if v is not None})
    if name == "avd":
        return AvdBackend(**{k: v for k, v in kw.items() if v is not None})
    raise ValueError(f"unknown backend '{name}' (use redroid or avd)")
