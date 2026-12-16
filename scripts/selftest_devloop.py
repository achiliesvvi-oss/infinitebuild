"""Fast dev loop test with a fake React Native project, fake Gradle and fake Metro.
Run from an empty folder:
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=$PWD/home python /path/to/scripts/selftest_devloop.py"""
import asyncio, json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
P = Path.cwd() / "rnproj"
os.environ.setdefault("INFINITEBUILD_METRO_PORT", "18091")
PORT = os.environ["INFINITEBUILD_METRO_PORT"]
METRO = Path.cwd() / "fakemetro.py"
METRO.write_text(f'''from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b"packager-status:running")
    def do_POST(self): open("{P}/reloads","a").write("r\\\\n"); self.send_response(200); self.end_headers()
HTTPServer(("127.0.0.1",{PORT}),H).serve_forever()
''')
os.environ["INFINITEBUILD_METRO_CMD"] = f"{sys.executable} {METRO}"
(P / "android/app/src/main").mkdir(parents=True, exist_ok=True); (P / "src").mkdir(exist_ok=True)
(P / "package.json").write_text(json.dumps({"dependencies": {"react-native": "0.76.0"}, "scripts": {}}))
(P / "android/app/build.gradle").write_text('android { defaultConfig { applicationId "com.platter.demo" } }')
(P / "android/app/src/main/AndroidManifest.xml").write_text("<manifest/>")
(P / "src/App.tsx").write_text("v1")
g = P / "android/gradlew"
g.write_text(f'#!/bin/bash\necho "$@" >> {P.parent}/gradle-calls.log\n[ "$1" = --stop ] && exit 0\nsleep 1; mkdir -p app/build/outputs/apk/debug\necho "$(date +%s%N)" > app/build/outputs/apk/debug/app-debug.apk\n')
g.chmod(0o755)
n = 0
def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c: sys.exit(1)
    n += 1
async def main():
    from infinitebuild import mcp_server as M
    r = await M.app_update(str(P)); check("rebuilt + installed" in r and "for arm64-v8a" in r, "first run builds for the device CPU and installs")
    (P / "src/App.tsx").write_text("v2")
    r = await M.app_update(str(P)); check("JS reload only" in r, "JS edit: no build, no install")
    check((P / "reloads").exists(), "reload sent through Metro")
    (P / "android/app/src/main/AndroidManifest.xml").write_text("<manifest><x/></manifest>")
    r = await M.app_update(str(P)); check("rebuilt + installed" in r and "delta 2" in r, "native edit: rebuild + delta install")
    pkg = json.loads((P / "package.json").read_text()); pkg["scripts"]["lint"] = "eslint"
    (P / "package.json").write_text(json.dumps(pkg))
    r = await M.app_update(str(P)); check("JS reload only" in r, "package.json script change is not native")
    pkg["dependencies"]["react-native-maps"] = "1.18.0"; (P / "package.json").write_text(json.dumps(pkg))
    r = await M.app_update(str(P)); check("rebuilt" in r, "new native dependency rebuilds")
    apk = json.loads((Path(os.environ["INFINITEBUILD_HOME"]) / "devloop.json").read_text())["projects"][str(P)]["apk"]
    r = await M.install_apk(apk, "all", "com.platter.demo"); check("skipped (already installed) 2" in r, "identical APK install skipped")
    from infinitebuild import devloop as DL
    log = P.parent / "gradle-calls.log"
    check("-Dorg.gradle.daemon.idletimeout=600000" in log.read_text(), "builds ask Gradle's daemon to quit when idle")
    DL.GRADLE_IDLE_STOP, DL.GRADLE_IDLE_CHECK = 0, 0.1
    for t in list(DL._STOPPERS.values()):
        t.cancel()
    DL._STOPPERS.clear()
    r = await M.app_update(str(P), force_build=True)
    await asyncio.sleep(0.6)
    check(log.read_text().splitlines()[-1].strip() == "--stop", "after the idle time the Gradle/Kotlin daemons are stopped")
    DL.GRADLE_IDLE_STOP, DL.GRADLE_IDLE_CHECK = 600, 60
    r = await M.optimize_gradle(str(P)); check("org.gradle.caching=true" in r, "gradle tuning added")
    r = await M.optimize_gradle(str(P)); check("nothing changed" in r, "gradle tuning idempotent")
    print(f"\nALL {n} DEVLOOP CHECKS PASSED")
try:
    asyncio.run(main())
finally:
    subprocess.run(["pkill", "-f", str(METRO)])
