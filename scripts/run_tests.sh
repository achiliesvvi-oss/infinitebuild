#!/usr/bin/env bash
# Run every test suite locally against simulated devices (same as CI). Needs ffmpeg for the core suite.
set -uo pipefail
R="$(cd "$(dirname "$0")" && pwd)"; T="$(mktemp -d)"; fail=0
command -v ffmpeg >/dev/null && ffmpeg -loglevel error -f lavfi -i testsrc=size=720x1280:rate=30 -frames:v 60 \
  -c:v libx264 -g 20 -bf 0 -pix_fmt yuv420p -f h264 "$T/test.h264"
run() { name=$1; shift; mkdir -p "$T/$name"; rm -rf /tmp/fakeadb
  full="$(cd "$T/$name" && env -u no_proxy -u NO_PROXY "$@" 2>&1)"
  # the result line, even when log output from a server printed after it
  out="$(printf '%s\n' "$full" | grep -E 'PASSED|ALL OK|FAIL' | tail -1)"; [ -n "$out" ] || out="$(printf '%s\n' "$full" | tail -1)"
  case "$out" in *PASSED*|*"ALL OK"*) echo "✅ $name: $out";; *) echo "❌ $name: $out"; fail=1;; esac; }
A="INFINITEBUILD_ADB=$R/fake_adb.py"
run core     env FAKE_H264="$T/test.h264" $A INFINITEBUILD_HOME="$T/core/home" python3 "$R/selftest.py"
mkdir -p "$T/lean/bin" && ln -sf "$R/fake_docker.py" "$T/lean/bin/docker"
run lean     env PATH="$T/lean/bin:$PATH" FAKE_DOCKER_LOG="$T/lean/docker.log" FAKE_ADB_DEVICES=emulator-5554,emulator-5556,127.0.0.1:5600 \
             $A INFINITEBUILD_HOME="$T/lean/home" python3 "$R/selftest_lean.py"
run devloop  env $A INFINITEBUILD_HOME="$T/devloop/home" python3 "$R/selftest_devloop.py"
run pos      env $A INFINITEBUILD_HOME="$T/pos/home" python3 "$R/selftest_pos.py"
run agent    env $A INFINITEBUILD_HOME="$T/agent/home" python3 "$R/selftest_agent.py"
run ios      python3 "$R/selftest_ios.py"
run wave     env $A INFINITEBUILD_HOME="$T/wave/home" python3 "$R/selftest_wave.py"
run windows  env $A INFINITEBUILD_HOME="$T/windows/home" python3 "$R/selftest_windows.py"
run loop     env $A INFINITEBUILD_HOME="$T/loop/home" FAKE_ADB_STATE="$T/loop/fake" python3 "$R/selftest_loop.py"
run safety   env $A INFINITEBUILD_HOME="$T/safety/home" FAKE_ADB_STATE="$T/safety/fake" python3 "$R/selftest_safety.py"
run hardening env $A INFINITEBUILD_HOME="$T/hardening/home" FAKE_ADB_STATE="$T/hardening/fake" python3 "$R/selftest_hardening.py"
run posthog  env $A INFINITEBUILD_HOME="$T/posthog/home" FAKE_ADB_STATE="$T/posthog/fake" python3 "$R/selftest_posthog.py"
run compare  python3 "$R/../addons/maestro-compare/tests/test_ib_compare.py"
run release  env INFINITEBUILD_HOME="$T/release/home" python3 "$R/selftest_release.py"
rm -rf "$T"; exit $fail
