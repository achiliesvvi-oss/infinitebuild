"""Tests lean mode, developer mode, Google Play services checks, pause/resume and image config
using a fake docker + fake adb. Run from an empty folder:
  mkdir -p bin && ln -sf /path/to/scripts/fake_docker.py bin/docker
  PATH=$PWD/bin:$PATH FAKE_DOCKER_LOG=$PWD/docker.log FAKE_ADB_DEVICES=emulator-5554,emulator-5556,127.0.0.1:5600 \
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=$PWD/home python /path/to/scripts/selftest_lean.py"""
import asyncio, json, os, sys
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
    print("ALL OK")
asyncio.run(main())
