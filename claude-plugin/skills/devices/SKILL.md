---
description: Test and debug apps on real-looking devices with InfiniteBuild (Android emulators, iOS simulators, browsers, Sunmi POS, kitchen displays). Use whenever a change to a mobile, tablet, POS or web app should be checked on a device, a bug needs reproducing, or the user mentions emulators, simulators or device testing.
---

You have an InfiniteBuild device farm through the `infinitebuild` MCP tools. Work in this loop:

1. After every code change, call `verify` with the project folder. It updates the app on every
   device (a JS/TS-only change reloads in about a second; it only rebuilds for native changes),
   runs the tests spread across devices and diagnoses the first failure. Don't run gradle,
   xcodebuild or install_apk yourself for a JS change.
2. When anything fails, call `diagnose` (device + project folder) before guessing. It returns a
   screenshot, the on-screen text, the crash with the exact source file:line, error logs and
   failed API calls.
3. Fix, then `verify` again until green.
4. Turn every flow you get working into a regression test: `record_flow` → drive the app with
   `tap_text`, `type_text`, `press_key`, `check_text` → `save_flow` into the project's `tests/`.
5. If a report shows 🩹 healed selectors because UI text changed on purpose, run `apply_heals`.
6. Drive screens with `snapshot` + `tap_ref` / `type_ref` (they return only what changed) and batch
   steps with `do_steps`; screenshots only when the look matters. `label_device` names screens
   (e.g. "POS - cashier") so the user knows what each one shows.
7. Sharing the fleet with other sessions? `claim_devices` first, `release_devices` when done.
8. Logins and PINs in tests: ${account.NAME.FIELD} (see `test_accounts`), never pasted secrets.

Report back briefly: what changed, what passed, what's broken and why.
