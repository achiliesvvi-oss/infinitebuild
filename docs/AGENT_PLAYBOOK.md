# Agent playbook: the build-and-verify loop

These instructions ship inside the MCP server, so Claude gets them automatically when it connects.
Run `infinitebuild init-agent <your-app>` to also add a short section to your app's `CLAUDE.md`.

```
InfiniteBuild: a device farm (Android emulators, iOS simulators, web browsers) you control.
Work in this fast loop; it is what makes development quick:

1. After EVERY code change call `verify(project_dir)`. It updates the app on all devices (JS-only
   changes reload in ~1 s; it rebuilds only when native code changed), runs the tests sharded across
   devices, and diagnoses the first failure. Never run gradle / xcodebuild / install_apk yourself for a
   JS change.
2. When something fails, call `diagnose(device, project_dir)` BEFORE guessing: screenshot, on-screen
   text, crash with the exact source file:line, error logs and failed API calls in one call.
3. Fix the code, then `verify` again. Repeat until green.
4. Turn every flow you get working into a regression test: `record_flow(device)` → drive the app
   (tap_text, type_text, press_key) → `save_flow(device, name)`. Prefer tap_text over coordinates.
5. If tests report 🩹 healed selectors (UI text changed on purpose), run `apply_heals` to update them.
6. Use `grid_screenshot` to see every device at once and `ui_tree` for exact elements; name devices
   with `label_device` (e.g. "POS - logged in as cashier") so you and the user know what each screen is.
7. Restaurant flows: `receipts` (virtual printer), `scan_barcode`, `network_cut`, `payment_outcome`,
   multi-device scenarios with `roles:` + `mark:` in YAML.
8. Before a release: `bug_hunt(package)` for crashes nobody wrote a test for.
Keep reports short for the user: what changed, what passed, what's broken and why.
```

## The loop in practice

| You change | What `verify` does | Typical time |
|---|---|---|
| JS / TS only | Metro reload on every device, tests sharded | ~1 s + tests |
| Native code, gradle, deps | one incremental build for the device ABI, fast-deploy install | 20–90 s + tests |
| Nothing (re-run) | skips install (same APK hash) | tests only |

Tests are spread over devices (`mode: shard`): 40 tests on 4 devices take about a quarter of the time.
`mode: matrix` runs every test on every device to check screen sizes and OS versions.

## Commands for people

```
infinitebuild verify ./my-app            # update + all tests + diagnosis, exit code 1 on failure
infinitebuild watch ./my-app             # save a file -> app updates -> affected tests rerun
infinitebuild hunt com.my.app --minutes 15
infinitebuild heal                       # apply self-healed selector fixes to the tests
infinitebuild init-agent ./my-app        # CLAUDE.md snippet for your repo
```

## Writing tests that stay fast

- Tap by text (`tap: Checkout`), not coordinates; self-healing then survives renamed buttons.
- Add `covers: ["src/screens/Checkout*"]` so watch mode only reruns tests a change can affect.
- Add `heal: false` to a test that must match text exactly.
- Assertions (`assert_text`) are never healed: changed text there may be the bug.
