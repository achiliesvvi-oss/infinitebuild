# Roadmap

Want to help? Pick an item, comment on its issue, and read [CONTRIBUTING.md](CONTRIBUTING.md). Sizes: **S** is about a day, **M** a few days, **L** a week or more.

## ✅ Done
Android emulators (Docker + official emulator), phone, tablet, POS, KDS and Sunmi profiles, web browsers, iOS simulators, live H.264 video, Mac app (Dock + menu bar), dashboard (device picker, type switching, names, full screen, keyboard passthrough, APK drag & drop, screenshots, recording), Claude MCP tools, YAML tests, crash and freeze detection, explore mode, chaos testing, API capture, mocks, network conditions, visual regression, load testing, bug bundles, CI mode, Play services images, lean mode, developer mode, fast app updates (JS reload vs native rebuild).

## Claude as a tester
| # | Item | Size | Where |
|---|---|---|---|
| 1 | Plain-English tests: "test that a cashier can refund an order" → explore, write YAML, run, save | M | `mcp_server.py`, `explorer.py` |
| 2 | Self-healing tests: when a selector breaks, find the new element and propose the YAML fix | M | `testrunner.py` |
| 3 | Overnight bug hunts: scheduled explore + chaos on all devices, morning report with videos | M | new `hunts.py`, `ci.py` |
| 4 | Visual design review: cut-off text, overlaps, contrast, compared against a design image | M | `visual.py` |
| 5 | Accessibility checks: tap-target size, missing labels, large-font breakage | S | new `a11y.py` |
| 6 | Fix loop: crash → stack trace + logs → code fix → `app_update` → re-test until green | M | `mcp_server.py` |

## Restaurant & POS
| # | Item | Size | Where |
|---|---|---|---|
| 7 | ✅ ESC/POS network printer done. **Next:** Sunmi built-in printer (AIDL service stub app `woyou.aidlservice.jiuiv5`), Star mode, Bluetooth | L | new `android/printer-stub/` |
| 8 | ✅ Payment outcomes for Stripe, SumUp, Adyen, Square + custom. **Next:** on-device terminal SDK stubs (card tap UI) | L | |
| 9 | ✅ Multi-device scenarios with hop timing | | |
| 10 | ✅ `repeat: {times, every}` | | |
| 11 | ✅ `offline:` step / `network_cut` tool | | |
| 12 | ✅ `scan:` (keyboard wedge, Sunmi, any broadcast) | | |

## Development speed
| # | Item | Size | Where |
|---|---|---|---|
| 13 | Live code panel: edit, then watch all devices update side by side | M | dashboard |
| 14 | Saved scenes: one click restores "logged in + 3 open orders" everywhere | S | `state_save/load` in dashboard |
| 15 | Deep-link launcher listing the app's screens | S | dashboard, `devloop.py` |
| 16 | Live log panel per device with errors highlighted | S | dashboard, `device.logs` |
| 17 | Replay or edit a captured API call, turn it into a mock | S | dashboard, `network.py` |
| 18 | Performance timeline: frames, memory and slow API calls on one timeline | M | `device.perf`, dashboard |

## Dashboard
| # | Item | Size |
|---|---|---|
| 19 | Layouts: grid / compare two / wall | S |
| 20 | Draw on a screenshot and send it as a bug report | S |
| 21 | Rotation, dark mode and font-size switches | S |
| 22 | Notification shade + "send test push" button | S |
| 23 | Command palette (Cmd+K) | S |
| 24 | Device audio in the browser (KDS chimes) | M |

## Reliability
| # | Item | Size |
|---|---|---|
| 25 | Health monitor: auto-restart stuck devices, RAM and CPU warnings | S |
| 26 | One-click repair: adb reconnect, disk cleanup, snapshot rebuild | S |
| 27 | Self-update | S |
| 28 | ~~Native Mac app with a menu-bar icon~~ ✅ done (pywebview); next: launch at login, Sparkle-style updates, a signed .dmg | S |

## Product & community
| # | Item | Size |
|---|---|---|
| 29 | Hosted cloud version (separate project: accounts, billing, multi-tenant isolation) | L |
| 30 | Share a live device by link (view-only or control) | M |
| 31 | Branded test reports (PDF and web) | S |
| 32 | CI integrations: GitHub Action published to the marketplace, GitLab, Bitrise | S |
| 33 | iOS: real devices over USB (WebDriverAgent), Apple Silicon performance tuning | L |
| 34 | Public Python and TypeScript SDKs | M |

## Done in the agent-tools batch
- [x] `verify`: update + sharded tests + diagnosed first failure, one call
- [x] `diagnose`: crash mapped to source file:line, RN red screens, failed API calls
- [x] Record a session into a YAML test (`record_flow` / `save_flow`)
- [x] Self-healing selectors + `apply_heals`
- [x] Shard / matrix suite runner
- [x] `infinitebuild watch` with `covers:` and a dashboard status pill
- [x] `bug_hunt` with deduplicated crashes
- [x] Playbook in the MCP server + `infinitebuild init-agent`

## Done: distribution
- [x] Renamed to InfiniteBuild (settings carried over from DroidFleet)
- [x] One-line installer (`install.sh`)
- [x] In-app updates from GitHub releases, rollback, release workflow gated on tests
- [x] Claude Code plugin (MCP server + skills) with pre-approved tools via `connect-claude`
- [ ] Signed + notarized .dmg (needs an Apple Developer account)

## Done in 0.3 (ideas taken from Mobile MCP, Maestro, agent-device, MobAI, BrowserStack, TestMu, Google DDP, QualGent, Autosana, Limrun, QA.tech)
- [x] Element refs + settle diffs, batch steps, device claims
- [x] Same-device retries + flaky detection, tags, history by commit, test accounts, HTML reports
- [x] doctor, connect other AI tools, MCP over HTTP with a token, GitHub/Linear bugs
- [x] Accessibility checks, Maestro export, view-only share links, start time + jank, launch options, foldables, clipboard
- [x] Card-tap simulation and Bluetooth printer capture (debug-build hooks)
- [ ] Android clipboard (needs a helper app on the device)
- [ ] Rented real devices (cloud providers)
