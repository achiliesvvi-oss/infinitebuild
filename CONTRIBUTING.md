# Contributing to InfiniteBuild

Thanks for helping! InfiniteBuild runs many Android emulators, iOS simulators and web browsers at once and lets AI agents (like Claude) and people control and test them. Every kind of contribution is welcome: code, docs, bug reports, device profiles, test cases.

Run them all with `bash scripts/run_tests.sh`.

## Quick start (5 minutes, no emulator needed)

```bash
git clone <repo> && cd infinitebuild
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
python -m playwright install chromium
python3 -m venv ~/.infinitebuild-mitm && ~/.infinitebuild-mitm/bin/pip install mitmproxy

# the test suites use simulated devices, so they run anywhere (Linux, macOS, CI)
mkdir -p /tmp/dft && cd /tmp/dft
INFINITEBUILD_ADB=$OLDPWD/scripts/fake_adb.py INFINITEBUILD_HOME=/tmp/dft/home python $OLDPWD/scripts/selftest.py
```

There are fifteen suites. All must pass before a pull request is merged; CI runs them automatically:

| Suite | Covers |
|---|---|
| `scripts/selftest.py` | devices, test runner, crashes, explore mode, API capture, mocks, web devices, dashboard, live video |
| `scripts/selftest_lean.py` | lean mode, developer mode, Play services checks, pause/resume (fake Docker) |
| `scripts/selftest_devloop.py` | fast app updates: JS reload vs native rebuild (fake Gradle + Metro) |
| `scripts/selftest_ios.py` | iOS simulators (fake `xcrun` + `idb`) |
| `scripts/selftest_pos.py` | receipt printer, multi-device scenarios, scanner, network cuts, payment outcomes |
| `scripts/selftest_wave.py` | refs + diffs, batch steps, claims, tags, flaky, history, accounts, reports, a11y, Maestro export, share links, perf, card taps, Bluetooth prints, HTTP MCP |
| `scripts/selftest_windows.py` | cross-platform pieces; on Windows CI: processes, locks, junctions, shortcuts, launcher, dashboard, PowerShell installers |
| `scripts/selftest_release.py` | installer, in-app updates, rollback, Claude Code plugin + approvals |
| `scripts/selftest_loop.py` | ticket loop (before/after, conditions, regressions, shrink, race, memory), server API, jobs, webhook, autopilot |
| `scripts/selftest_safety.py` | 107 attack tests: policy, audit tampering, CSRF/DNS rebinding, LAN exposure, lockouts, path tricks, kill switch, budgets, approvals, data-loss checks, canaries, scoped tokens, clean room |
| `scripts/selftest_hardening.py` | 48 regression tests for the full security audit: dashboard key, shell quoting, secrets in steps, token scopes, real-device approvals, path confinement, web device limits, printer limits, webhook trust |
| `scripts/selftest_posthog.py` | PostHog: every SDK format, hold mode, forced flags (also on a real browser device), `assert_event`, before/after diffs; opt-in usage statistics and their limits |
| `tests/fuzz_security.py` | property-based fuzzing of redaction, masking, ticket parsing, web checks and ID handling |
| `addons/maestro-compare/tests/test_ib_compare.py` | the standalone Maestro before/after add-on (fake `maestro` + `adb`) |
| `scripts/selftest_agent.py` | verify, diagnose (source lines), recorded flows, sharding, self-healing, watch, bug hunts |

How to run each one is written at the top of its file.

## Ways to help

- **Pick an item from [ROADMAP.md](ROADMAP.md).** Each one says how big it is and which files it touches. Comment on the matching issue first so two people don't build the same thing.
- **Add a device profile:** screen sizes live in `infinitebuild/profiles.py`. Real Sunmi, PAX, Imin or Zebra specs are very welcome.
- **Write a backend** for a new way of running devices (Genymotion, cloud phones, real USB phones, Cuttlefish). See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#backends).
- **Report a bug** with the template. Include `infinitebuild status`, your OS, and the backend.

## Ground rules

- **Keep it working without real devices.** Every feature needs a test in one of the suites, using the fakes in `scripts/` (`fake_adb.py`, `fake_docker.py`, `fake_xcrun.py`, `fake_idb.py`). Extend a fake when you need new device behavior.
- **Device control goes through the device classes.** New features call methods on `Device` (Android), `IOSDevice` or `WebDevice`. They never shell out to `adb` or `xcrun` directly, so every feature works on every platform, or says clearly that it doesn't.
- **Claude-facing tools** live in `infinitebuild/mcp_server.py`. Their docstrings are what the AI reads, so write them as instructions: when to use the tool, what it returns, and what not to do.
- **The dashboard** is a single file, `infinitebuild/dashboard.html`: plain HTML, CSS and JS, no build step. It's served fresh on every request, so a browser refresh shows your change.
- **Python 3.10+**, type hints, `async` for anything that talks to a device.
- **Small pull requests** with one feature or fix each, a clear title, and a screenshot or GIF for UI changes.
- **No secrets or real customer data** in tests, fixtures or screenshots.

## Pull request checklist

- [ ] All test suites pass locally (`bash scripts/run_tests.sh`)
- [ ] New behavior has a test
- [ ] README or docs are updated if users will notice the change
- [ ] UI changes include a screenshot

## Licensing of contributions

InfiniteBuild is licensed under Apache 2.0. By submitting a pull request, you agree that your contribution is licensed under the same terms (Apache 2.0, section 5). Please only submit work you have the right to share.
