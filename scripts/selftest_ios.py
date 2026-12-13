"""iOS simulator support, tested with fake `xcrun` and `idb` (runs anywhere, no Mac needed).
Run from an empty folder:  python /path/to/scripts/selftest_ios.py"""
import asyncio, json, os, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
os.environ["INFINITEBUILD_XCRUN"] = str(HERE / "fake_xcrun.py")
os.environ["INFINITEBUILD_IDB"] = str(HERE / "fake_idb.py")
os.environ.setdefault("FAKE_IOS_STATE", str(Path.cwd() / "ios_state.json"))
os.environ.setdefault("INFINITEBUILD_HOME", str(Path.cwd() / "home"))
os.environ.setdefault("INFINITEBUILD_ADB", "/nonexistent-adb")  # iOS only: no Android devices
os.environ.setdefault("INFINITEBUILD_IOS_CRASH_DIR", str(Path.cwd() / "crashes"))
Path(os.environ["FAKE_IOS_STATE"]).unlink(missing_ok=True)
n = 0
def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c: sys.exit(1)
    n += 1
def state(): return json.loads(Path(os.environ["FAKE_IOS_STATE"]).read_text())["devices"]

async def main():
    from infinitebuild import fleet, mcp_server as M
    r = await M.fleet_up("ios-iphone:2,ios-ipad:1")
    check("ios-iphone: started 2/2" in r and "ios-ipad: started 1/1" in r, "iOS simulators created and booted")
    names = sorted(d["name"] for d in state().values())
    check(names == ["InfiniteBuild ipad #1", "InfiniteBuild iphone #1", "InfiniteBuild iphone #2"], f"named per type {names}")
    types = {d["name"]: d["type"] for d in state().values()}
    check(types["InfiniteBuild iphone #1"] == "iPhone 16" and types["InfiniteBuild ipad #1"] == "iPad (10th generation)",
          "newest matching model picked (iPhone 16, not 16 Pro / SE)")
    st = await M.fleet_status()
    check(st.count("iOS 18.2") == 3, "fleet_status lists iOS devices with version")
    devs = await fleet.devices("all")
    phone = next(d for d in devs if state()[d.udid]["name"] == "InfiniteBuild iphone #1")
    check(await phone.size() == (1179, 2556), "size in pixels")
    shot = await M.screenshot(phone.serial)
    check("1179x2556" in shot[0] and shot[1].data[:2] == b"\xff\xd8", "screenshot via simctl")
    await M.launch_app("com.infinitebuild.store", phone.serial)
    tree = await M.ui_tree(phone.serial)
    check('"Order"' in tree and "*" in tree, "accessibility tree via idb")
    el = next(e for e in await phone.ui_elements() if e.text == "Order")
    check(el.bounds == (120, 900, 1059, 1080), f"element bounds converted points->pixels {el.bounds}")
    r = await M.tap_text(phone.serial, "Order")
    taps = state()[phone.udid]["taps"]
    check("ok on 1/1" in r and taps[-1] == [196.0, 330.0], f"tap converted pixels->points {taps[-1]}")
    check(state()[phone.udid]["screen"] == "checkout", "tap navigated the app")
    await M.type_text(phone.serial, "no onions")
    await M.press_key(phone.serial, "ENTER")
    s = state()[phone.udid]
    check(s["typed"] == ["no onions"] and ["key", "40"] in s["events"], "typing + keys via idb")
    await M.press_key(phone.serial, "HOME")
    check(state()[phone.udid]["screen"] == "springboard", "HOME button")
    await M.set_location(phone.serial, place="dubai-marina")
    check(state()[phone.udid]["location"] == "25.0805,55.1403", "GPS via simctl location")
    r = await M.ios_push(phone.serial, "com.infinitebuild.store", "New order #7", "1x Falafel")
    p = state()[phone.udid]["pushes"][-1]
    check(p["payload"]["aps"]["alert"]["title"] == "New order #7", "push delivered without APNs")
    await M.set_appearance(phone.serial, True)
    check(state()[phone.udid]["appearance"] == "dark", "dark mode")
    Path("Store.app").mkdir(exist_ok=True); (Path("Store.app") / "Info.plist").write_text("x")
    import zipfile
    with zipfile.ZipFile("Store.zip", "w") as z: z.write("Store.app/Info.plist")
    await phone.install("Store.zip")
    check("Store.app" in state()[phone.udid]["installed"], "zipped .app installs")
    r = await M.tap_text(phone.serial, "Settings")
    check(state()[phone.udid]["screen"] == "settings", "tapping on the home screen")
    from infinitebuild.labels import set_label
    await M.label_device(phone.serial, "Store app - iPhone")
    shot = await M.screenshot("Store app - iPhone")
    check("1179x2556" in shot[0], "device names work for iOS")
    # YAML test on iOS
    Path("t.yaml").write_text("name: iOS order\napp: com.infinitebuild.store\nplatform: all\nsteps:\n  - launch\n"
                              "  - tap: Order\n  - assert_text: Checkout\n  - screenshot: done\n")
    r = await M.run_test("t.yaml", phone.serial)
    check("1/1 passed" in r, "YAML test runs on iOS")
    # crash detection from a crash report
    Path(os.environ["INFINITEBUILD_IOS_CRASH_DIR"]).mkdir(exist_ok=True)
    await phone.clear_logs()
    (Path(os.environ["INFINITEBUILD_IOS_CRASH_DIR"]) / "Store-2026-12-13.ips").write_text(
        json.dumps({"app_name": "Store"}) + f'\n{{"exception": {{"type": "EXC_BAD_ACCESS", "signal": "SIGSEGV"}}, "Simulator": "{phone.udid}"}}')
    c = await M.crashes(phone.serial, "com.infinitebuild.store")
    check("EXC_BAD_ACCESS" in c, "crash reports picked up")
    # live video via idb
    if os.environ.get("FAKE_H264"):
        from infinitebuild.stream import ios_h264
        kinds = []
        async for k, _ in ios_h264(phone.serial):
            kinds.append(k)
            if len(kinds) > 10: break
        check(kinds[0] == -1 and kinds[1] == 1, "live H.264 stream via idb")
    r = await M.set_screen(phone.serial, "tablet")
    check("FAILED" in r and "fixed screen" in r, "resizing iOS explains it isn't possible")
    r = await M.fleet_down(include_web=False)
    check("3 iOS" in r and state() == {}, "fleet_down deletes InfiniteBuild simulators")
    print(f"\nALL {n} iOS CHECKS PASSED")

asyncio.run(main())
