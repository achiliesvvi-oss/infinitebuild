---
description: Run tests and check apps on emulators, simulators and devices with InfiniteBuild. Use whenever the user says things like "run my tests", "run these tests on my emulator", "test it on the tablet / iPhone / POS / kitchen display", "check this works on Android", "does checkout still work", or mentions emulators, simulators, devices, test runs or a screen they want checked.
---

You have an InfiniteBuild device farm through the `infinitebuild` MCP tools.

**Plain requests go straight to the `test` tool.** Pass the user's own words:
- "run my tests" → `test()`
- "run these tests on my emulator" → `test(what=<the files or folder they mean>, on="emulator")`
- "test checkout on the tablet" → `test(what="checkout", on="tablet")`
- "run the payments tests on the iPhone and the POS" → `test(what="payments", on="iphone pos")`
It finds the tests, starts a device of that kind if none is running, puts the newest app code on it,
runs everything and diagnoses the first failure. Don't ask the user for paths, device IDs or app IDs
first; ask only if `test` says it couldn't find what they meant. Reply with the result in a few lines
and the report path.

"Open InfiniteBuild" / "open my emulators" / "show me the devices" / "show me the tablet": call
`open_dashboard` (device= and only_device=True for one device). If it says the app's window is showing
them, you're done: don't open a browser tab. Only if it returns an address, open it once in your
built-in browser panel, and reuse that tab next time. If the panel can't load localhost, call
`remote_control_link` (it asks the user first). Never call `fleet_up` to "open" devices: it starts new ones.

Real phones and tablets plugged in by USB show up marked REAL. Someone may be testing on them by hand,
so use one only when the user names it or says "real" ("run checkout on my real phone"); never include
them in "all". Their screen size, language and network settings are never changed.

If no saved test matches ("test the new refund screen"), drive the app yourself with `snapshot`,
`tap_ref`, `type_ref` and `do_steps`, report what you saw, then offer to save it as a test
(`record_flow` → `save_flow`).

While building:
1. After every code change call `verify` (or `test`). Never run gradle, xcodebuild or install_apk
   yourself for a JS change.
2. On a failure call `diagnose` before guessing; `test_history` says which commit broke a test.
3. Sharing the fleet with other sessions? `claim_devices` first, `release_devices` when done.
4. Logins and PINs in tests: ${account.NAME.FIELD} (see `test_accounts`), never pasted secrets.
5. 🩹 healed selectors in a report mean UI text changed on purpose: run `apply_heals`.
