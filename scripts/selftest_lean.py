"""Tests lean mode, developer mode, Google Play services checks, pause/resume and image config
using a fake docker + fake adb. Run from an empty folder:
  mkdir -p bin && ln -sf /path/to/scripts/fake_docker.py bin/docker
  PATH=$PWD/bin:$PATH FAKE_DOCKER_LOG=$PWD/docker.log FAKE_ADB_DEVICES=emulator-5554,emulator-5556,127.0.0.1:5600 \
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=$PWD/home python /path/to/scripts/selftest_lean.py"""
import asyncio, json, os, sys
from pathlib import Path
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
async def main():
    from infinitebuild.backends import RedroidBackend, paused_serials
    from infinitebuild import fleet, mcp_server as M, images
    from infinitebuild.device import Device
    def ok(c, m):
        print(("ok   " if c else "FAIL ") + m)
        if not c: sys.exit(1)
    # lean redroid start
    images.save_config(lean=True, memory="1g", ephemeral=False)
    b = RedroidBackend()
    serial = await b.start(0, "phone")
    calls = [json.loads(l) for l in open(os.environ["FAKE_DOCKER_LOG"])]
    run = next(c for c in calls if c[0] == "run")
    ok(serial == "127.0.0.1:5600", "redroid start returns serial")
    ok("androidboot.redroid_width=1080" in run and "androidboot.redroid_height=2400" in run, "phone is 1080p (1080x2400)")
    ok("ro.config.low_ram=true" in run and "--memory-reservation" in run and "1g" in run and "--cpus" in run, f"lean flags passed")
    ok("--tmpfs" not in run, "not ephemeral by default")
    st = json.load(open("/tmp/fakeadb/127.0.0.1:5600.json"))
    ok(st.get("dev_mode") is True, "developer mode applied at boot")
    ok("com.android.egg" in st.get("disabled", []) and "com.android.settings" not in st.get("disabled", []), "debloat disables extras, keeps settings")
    images.save_config(ephemeral=True, memory="900m")
    b2 = RedroidBackend(); ok(b2._lean_docker_args()[-1].startswith("/data:rw") and b2.memory == "900m", "ephemeral + custom memory")
    # pause/resume registry
    n = await b.pause(["127.0.0.1:5600"]); ok(n == 1 and "127.0.0.1:5600" in paused_serials(), "pause recorded")
    ok("127.0.0.1:5600" not in await fleet.serials(), "paused device skipped by fleet")
    await b.resume(); ok("127.0.0.1:5600" in await fleet.serials(), "resume clears")
    # gms
    r = await M.play_services_status("emulator-5554,emulator-5556")
    ok("emulator-5554: play_services=True running=True checked_in=True ready_for_fcm=True" in r, "GMS ready on gapps device")
    ok("emulator-5556: play_services=False" in r, "GMS missing detected")
    # usage
    u = await M.fleet_usage(); ok("742.3 MB RAM" in u and "312.0 MB disk" in u and "1600.0 MB" in u, "usage measured")
    # debug tools
    await M.debug_app("com.platter.demo", "emulator-5554", wait_for_debugger=True)
    ok(json.load(open("/tmp/fakeadb/emulator-5554.json")).get("debug_app") == "com.platter.demo", "debug_app set")
    ok("ok on 1/1" in await M.debug_overlay("emulator-5554", "layout_bounds"), "debug overlay")
    # image tag picking + config
    ok(images._pick_built_tag({"a:1"}, {"a:1", "redroid/redroid:13.0.0-mindthegapps"}, "13.0.0") == "redroid/redroid:13.0.0-mindthegapps", "built tag detected")
    images.save_config(redroid_image="infinitebuild/redroid-gapps:13.0.0")
    ok(RedroidBackend().image == "infinitebuild/redroid-gapps:13.0.0", "gapps image becomes fleet default")
    from infinitebuild.backends import build_sunmi_image
    # memory budget: only as many emulators as fit
    from infinitebuild import resources as R
    os.environ["INFINITEBUILD_FAKE_MEMORY"] = "16384,7000"   # 16 GB, 7 GB free
    n, why = R.emulators_that_fit(1536, 4)
    ok(n == 1 and "starting 1 of 4" in why, f"16 GB with 7 GB free: 1 more phone fits, not 4 ({n})")
    os.environ["INFINITEBUILD_FAKE_MEMORY"] = "65536,50000"
    ok(R.emulators_that_fit(1536, 4)[0] == 4, "a big machine starts them all")
    os.environ["INFINITEBUILD_FAKE_MEMORY"] = "8192,2500"
    n, why = R.emulators_that_fit(1536, 2)
    ok(n == 0 and "(none)" in why and "INFINITEBUILD_IGNORE_MEMORY" in why, "a full 8 GB machine starts none and says why")
    os.environ["INFINITEBUILD_IGNORE_MEMORY"] = "1"
    ok(R.emulators_that_fit(1536, 2)[0] == 2, "the check can be turned off")
    del os.environ["INFINITEBUILD_IGNORE_MEMORY"], os.environ["INFINITEBUILD_FAKE_MEMORY"]
    tot, av = R.memory_mb()
    ok(tot > 0 and 0 < av <= tot, f"reads this machine's memory ({tot} MB, {av} MB free)")
    # idle pause: emulators unused for a while pause; using one wakes it
    now = __import__("time").time() + 3600   # an hour from now: earlier real use is long past
    seen = {"emulator-5554": now - 3600, "emulator-5556": now - 30}
    ok(R.idle_emulators(["emulator-5554", "emulator-5556", "web-0", "127.0.0.1:5600"], now=now, minutes=10,
                        first_seen=seen) == ["emulator-5554"], "only emulators idle past the limit are picked")
    ok(R.idle_emulators(["emulator-5554"], now=now, minutes=0, first_seen=seen) == [], "idle_pause_minutes 0 turns it off")
    from infinitebuild.backends import AvdBackend
    await AvdBackend.pause(AvdBackend.__new__(AvdBackend), ["emulator-5554"])
    R.set_idle_paused(add=["emulator-5554"])
    ok("emulator-5554" in paused_serials() and "emulator-5554" not in await fleet.serials(), "an idle emulator is paused")
    devs = await fleet.devices("emulator-5554")
    ok([d.serial for d in devs] == ["emulator-5554"] and "emulator-5554" not in paused_serials()
       and "emulator-5554" not in R.idle_paused(), "naming a paused emulator wakes it up")
    await AvdBackend.pause(AvdBackend.__new__(AvdBackend), ["emulator-5556"])
    R.set_idle_paused(add=["emulator-5556"])
    ok("emulator-5556" in [d.serial for d in await fleet.devices("all")] and "emulator-5556" not in paused_serials(),
       "'all' wakes idle-paused emulators too")
    await AvdBackend.pause(AvdBackend.__new__(AvdBackend), ["emulator-5556"])  # paused by a person
    ok("emulator-5556" not in [d.serial for d in await fleet.devices("all")], "a person's own pause still keeps it out of 'all'")
    await AvdBackend.resume(AvdBackend.__new__(AvdBackend), ["emulator-5556"])
    ok("emulator-5554" in R.last_used(), "using a device records when (so it isn't paused mid-test)")
    # just looking (dashboard list, thumbnails) is not use, and wakes nothing
    R._last_write.clear(); before = R.last_used().get("emulator-5556", 0)
    import time as _t; _t.sleep(0.01)
    await fleet.devices("all", passive=True)
    ok(R.last_used().get("emulator-5556", 0) == before, "the dashboard's device list doesn't count as using a device")
    # long idle: stopped (memory freed); asking for it boots it again
    images.save_config(idle_stop_minutes=15)
    seen = {"emulator-5556": now - 7200}
    os.environ["FAKE_ADB_DEVICES"] = "emulator-5554,emulator-5556,127.0.0.1:5600"
    real_time = _t.time
    _t.time = lambda: now   # an hour from now
    try:
        stopped = await R.stop_idle(seen)
    finally:
        _t.time = real_time
    ok("emulator-5556" in stopped and "emulator-5556" in R.sleeping(), "an emulator idle 15+ minutes is stopped")
    os.environ["FAKE_ADB_DEVICES"] = "emulator-5554,127.0.0.1:5600"   # its process is gone
    started = []
    async def fake_start(self, i, profile="phone"):
        started.append((i, profile)); os.environ["FAKE_ADB_DEVICES"] = "emulator-5554,emulator-5556,127.0.0.1:5600"
        return f"emulator-{5554 + 2 * i}"
    from infinitebuild.backends import AvdBackend
    AvdBackend.start = fake_start
    os.environ["INFINITEBUILD_FAKE_MEMORY"] = "65536,50000"
    _got = [d.serial for d in await fleet.devices("all", passive=True)]
    ok("emulator-5556" not in _got and not started,
       "a stopped emulator isn't touched by just looking")
    devs = await fleet.devices("emulator-5556")
    ok([d.serial for d in devs] == ["emulator-5556"] and started == [(1, "phone")] and "emulator-5556" not in R.sleeping(),
       "asking for a stopped emulator boots it again (same slot, same type)")
    del os.environ["INFINITEBUILD_FAKE_MEMORY"]
    # the Bluetooth print watcher leaves idle devices completely alone
    from infinitebuild import pos_hw
    calls = []
    real_devices = fleet.devices
    async def spy(*a, **k):
        calls.append(k.get("passive")); return []
    fleet.devices = spy
    import json as _j
    (Path(os.environ["INFINITEBUILD_HOME"]) / "activity.json").write_text(_j.dumps({"emulator-5554": _t.time() - 3600}))
    task = asyncio.create_task(pos_hw.watch_bluetooth(interval=0.05)); await asyncio.sleep(0.4); task.cancel()
    ok(calls == [], "nothing used for 10+ minutes: the print watcher doesn't even list devices")
    (Path(os.environ["INFINITEBUILD_HOME"]) / "activity.json").write_text(_j.dumps({"emulator-5554": _t.time()}))
    task = asyncio.create_task(pos_hw.watch_bluetooth(interval=0.05)); await asyncio.sleep(0.4); task.cancel()
    ok(calls and all(c is True for c in calls), "and when it does look, it's passive (doesn't keep devices awake)")
    fleet.devices = real_devices
    print("ALL OK")
asyncio.run(main())
