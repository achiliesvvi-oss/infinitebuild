# InfiniteBuild

**Open-source device farm for AI agents and humans:** run many Android emulators, iOS simulators and web browsers at once, watch them all live, and let Claude (or any MCP client) see, control and test them.

![Four browser devices (iPhone, Android, iPad, desktop) placing the same order at once, live in the InfiniteBuild dashboard](docs/demo.gif)

[License: Apache 2.0](LICENSE) · [Contributing](CONTRIBUTING.md) · [Architecture](docs/ARCHITECTURE.md) · [Roadmap](ROADMAP.md) · [Security](SECURITY.md)

Run **many devices at once**: Android phones, tablets, **Sunmi POS** models and **web browsers** (as many as your machine has memory for; a Linux server runs dozens). You watch them all in one live dashboard, and **Claude can see and control every one of them**: tap, type, run tests, read the app's API calls, find crashes.

> **Status:** young project, few contributors. Every change runs fourteen test suites (including 155 attack tests) in CI against simulated
> devices on Linux and Windows; real-device coverage is thinner. It's **safe by default**: verified
> downloads, no silent updates, nothing pre-approved globally in Claude Code, a policy you can lock down,
> and an audit log of every tool call. See [SECURITY.md](SECURITY.md) before using it at work.

It isn't another Android Studio. It drops the parts that make Android Studio slow:

| Android Studio | InfiniteBuild |
|---|---|
| Heavy Java IDE, every emulator in its own window | No IDE. Devices run headless and you watch them all in one light web page |
| Cold boots that take minutes | Android-in-Docker (redroid) boots in about 10–20 s, and emulators resume from a saved "ready" snapshot in seconds |
| A crash means opening everything again | Docker restarts dead containers, and a watchdog restarts dead emulators |
| One or two emulators per laptop | Dozens on one Linux server (limited by RAM and CPU) |
| You click through tests by hand | Claude drives the devices, and YAML tests run on many devices in parallel |

---

## Install with a package manager (from 0.8.5)

| | Command |
|---|---|
| **Mac** (Homebrew) | `brew tap achiliesvvi-oss/infinitebuild https://github.com/achiliesvvi-oss/infinitebuild && brew install infinitebuild` |
| **Windows** (Scoop) | `scoop bucket add infinitebuild https://github.com/achiliesvvi-oss/infinitebuild; scoop install infinitebuild/infinitebuild` |
| **Any** (Python) | `pipx install infinitebuild` (or `pip install infinitebuild`) |

Then run **`infinitebuild setup`** once. It downloads the newest release, checks its SHA256 and
signed build provenance (the same checks as the installers below), and sets up Java, the Android
emulator, 4 phones and the app. Use `--devices 8` for more.

From then on, the `infinitebuild` command runs that app, and the app updates itself. `infinitebuild
where` shows which copy runs. The package manager only owns the small front door, so `brew upgrade` or
`scoop update` is rarely needed.

## Install on Windows

Open **PowerShell** (Start menu, type "PowerShell"), download the installer, read it, then run it:

```
irm https://raw.githubusercontent.com/achiliesvvi-oss/infinitebuild/main/install.ps1 -OutFile install.ps1
notepad install.ps1
powershell -ExecutionPolicy Bypass -File install.ps1
```

It only installs a release whose download matches its published SHA256 (and checks its signed build
provenance if the GitHub CLI is installed). Pin a version with `$env:INFINITEBUILD_VERSION="0.7.0"`.

It installs what's missing (Python, Java, the Android emulator; no admin rights needed), creates 4
phones and adds **InfiniteBuild** to the Start menu and desktop. The emulator needs Windows' built-in
**Windows Hypervisor Platform**; if it's off, the installer offers to turn it on (Windows asks for
permission once, then a restart).

**Light on your computer:** InfiniteBuild starts only as many emulators as fit in memory (about 3 GB
each). An emulator nobody has used for 5 minutes is paused (0% CPU), and after 15 minutes it is
stopped (its memory goes back to your computer). Using it again, from Claude, a test or a click on
its 💤 tile, wakes it: about a second after a pause, a few seconds after a stop. Change the timings
with `infinitebuild config idle_pause_minutes N` and `idle_stop_minutes N` (0 = never). With the
window minimized, the dashboard stops all video and polling, so InfiniteBuild itself uses no CPU. Microsoft Defender also re-scans the
emulators' disk images and build files all the time: `infinitebuild defender-exclusions` shows the
three folders it would exclude and asks before adding them (Windows asks for admin rights once).

On Windows you get Android emulators, Sunmi / POS / kitchen display profiles, real Android phones over
USB, web browsers and every Claude feature. iPhone and iPad simulators need a Mac (Apple only makes
them for macOS). The tray icon next to the clock has the same menu as the Mac menu-bar icon.

## Install (Mac)

In Terminal, download the installer, read it, then run it:

```
curl -fsSLO https://raw.githubusercontent.com/achiliesvvi-oss/infinitebuild/main/install.sh
less install.sh
bash install.sh
```

It only installs a release whose download matches its published SHA256 (and checks its signed build
provenance if the GitHub CLI is installed). Pin a version with `INFINITEBUILD_VERSION=0.7.0 bash install.sh`.

It installs everything that's missing (Python, Java, the Android emulator), creates 4 phones and
puts **InfiniteBuild.app** in your Applications folder. The first run takes 15–20 minutes, mostly
downloading Android. After that you open the app like any other.

**Updates** never install themselves. When a new version is out, the menu-bar icon and the dashboard
show **Update**; clicking it downloads the release, refuses it unless the checksum matches, installs
it and restarts the app (your devices keep running). **Go back to the previous version** undoes it.
`infinitebuild policy safe` turns update checks off entirely.

**Claude Code**: inside your app's folder, run `infinitebuild connect-claude`. It installs the plugin
and, **for that project only**, lets Claude drive emulators, run tests and prove tickets without
asking each time. Claude Code still asks before anything that sends data off your computer, runs your
dev tools directly or opens a device shell. `--approve none` pre-approves nothing;
`infinitebuild disconnect-claude` undoes it. Every call is in the audit log (`infinitebuild audit`).

### Publishing a new version (maintainers)

1. Once: `bash scripts/set_repo.sh <github-user>/infinitebuild`, then `bash scripts/publish.sh git@github.com:<github-user>/infinitebuild.git`
2. Each release: `bash scripts/release.sh 0.3.0 "What's new"`. GitHub runs every test suite and
   publishes the release only if they all pass; installed apps then offer the update.

---

## Just tell Claude

Once connected (`infinitebuild connect-claude`), talk normally in Claude Code:

- "run my tests"
- "run these tests on my emulator"
- "test checkout on the tablet"
- "run the payments tests on the iPhone and the POS"
- "check the new refund screen works on the kitchen display"

- "open InfiniteBuild here" / "show me the tablet": the dashboard opens in Claude's browser panel
  (it fits the narrow panel; one device at a time if you like)

Claude finds the tests, starts a device of that kind if none is running, puts your newest code on it,
runs everything and explains the first failure. Or type `/infinitebuild:test checkout on the tablet`.
In Terminal: `infinitebuild test checkout --on tablet`.

## Fix tickets and prove it (new in 0.5)

Give Claude a bug, an issue or a feature request ("fix https://github.com/acme/app/issues/42", or
`/infinitebuild:fix the orders list is empty after login`) and it works a loop that ends in proof:

1. **Before**: it reproduces the problem on your devices, with a screenshot after every step. If it
   only happens in dark mode, on a slow network, with large text, in landscape or right-to-left,
   InfiniteBuild finds that out. A long reproduction is cut down to the steps that trigger it.
2. **Fix**: Claude changes the code.
3. **After**: fresh devices, the new build, the same steps (they must pass now), every condition, your
   whole test suite (only *new* failures count against the fix), before and after compared screen by
   screen, crashes, API errors and speed.
4. **Verdict**: PASS/FAIL with a confidence score, an HTML report with before and after side by side,
   and a ready pull request description. After 5 failed attempts it hands over to you.

It remembers how each ticket was fixed, so similar tickets start with a hint. Two possible fixes are
raced on separate devices at the same time. The dashboard's 🎫 **Tickets** page shows them all.

**On a server** (`infinitebuild serve`, Docker, or the GitHub Action), AI agents and CI use the same
loop over a REST API with a job queue, each job on its own devices, and a labeled GitHub issue can
start an agent on its own branch. See [docs/SERVER.md](docs/SERVER.md).

### Visual review: intended change or regression?

Every check compares each step's screenshot with "before" and boxes the areas that changed. A pixel diff can't say whether a change *should* have happened, so a reviewer looks at the screens that changed most.

- **The agent** calls `ticket_visual_review` and gets before | after | changed images. It then answers `intended`, `regression` or `unclear` for each.
- **An independent Claude reviewer** can run inside every check, which is useful in CI and server mode. Set `INFINITEBUILD_VISUAL_REVIEW=claude` and `ANTHROPIC_API_KEY`. It sends those screenshots and the ticket title (secrets redacted) to Anthropic, so it is outbound and off unless you turn it on. The `safe` and `locked` profiles keep it off.

A review can only make a result worse. A regression fails the check, and an unclear screen lowers confidence a little. Nothing a reviewer says turns a FAIL into a PASS, so an agent can't approve its own fix. The verdicts and the boxed images appear in the report and the PR description.

## Safe by default

- **Verified installs and updates**: SHA256 checksums and signed build provenance for every release;
  updates only when you click.
- **Per-project approvals** in Claude Code; anything outbound, host-level or a device shell still asks.
- **Policy profiles**: `standard`, `safe` (nothing leaves the machine, no real phones, no updates),
  `locked` (also no project builds or device shells). Admins can set a managed policy users can't loosen.
- **Audit log** of every tool call, from Claude, any MCP client, the dashboard or the server API, with
  secrets masked and a hash chain that shows tampering (`infinitebuild audit --verify`).
- **Hardened against websites and the network**: CSRF, DNS-rebinding and clickjacking protection on
  the dashboard, no proxies or listeners open to the LAN, token lockouts, signed/replay-protected webhooks.
- **Prompt-injection aware**: text from the app under test is labelled as data for Claude.
- **Agent controls**: a kill switch only a person can release, rate limits, auto-freeze when an agent
  keeps hitting blocked tools, optional human approval, data-loss checks on everything outbound,
  canary credentials that trip if anything tries to leak them, scoped expiring tokens, clean-room
  devices between jobs, and `infinitebuild security-check`.
- **Supply chain**: pinned Actions, CodeQL, bandit, pip-audit, Scorecard, Dependabot, SBOM per release.
  [Threat model](docs/THREAT_MODEL.md).

Details: [SECURITY.md](SECURITY.md).

**Already using Maestro?** [`addons/maestro-compare`](addons/maestro-compare) is a single reviewable
file (standard-library Python, no network calls) that gives you just the before/after report for a
ticket and parallel runs across all your emulators and simulators, with your existing flows. Copy it
into your repo; you don't need the rest of InfiniteBuild.

## Real phones and tablets

Plug a phone or tablet in by USB (with USB debugging on), or pair one with adb over Wi-Fi, and it shows
up on the dashboard with a **REAL** badge, its model and battery. Watch and control it like any device.
Because someone may be testing on it by hand, "all devices" and "my emulator" never include it; Claude
uses it only when you name it or say "real" ("run checkout on my real phone"). Settings that would stay
changed on a real device (screen size, language, airplane mode, network capture) are never applied to it.

## New in 0.3: faster agents, stronger tests

**Claude works faster**
- `snapshot` → `tap_ref @e3` / `type_ref`: Claude sees a short list of elements and, after each action,
  only what changed on screen. Far fewer screenshots.
- `do_steps`: several steps in one call (`[launch, {tap: Menu}, {tap: Shawarma}, {assert_text: Checkout}]`).
- `claim_devices` / `release_devices`: several Claude sessions share one fleet without clashing.

**Tests you can trust**
- Failed tests are retried once **on the same device**; a pass on retry is reported as **flaky**.
- `tags: [payments, smoke]` in a test, then `infinitebuild test --tags payments`.
- Every result is saved with its git commit: `infinitebuild history orders` says which commit broke it.
- Test accounts: `infinitebuild account set manager pin 4321`, then `type: "${account.manager.pin}"`.
  Values never appear in chats, reports or logs.
- One self-contained **HTML report** per run (screenshots, crashes, failed API calls, flaky and healed).

**Quality checks**
- `accessibility_check` / the `accessibility` step: unlabeled buttons, small tap targets, low contrast.
- `start_time` (cold start) and `frame_stats` (jank), with `start_time` / `jank` test steps.
- Launch in another language or with launch arguments, foldable phones (`fold` / `unfold`), clipboard (iOS, web).

**Restaurant hardware**: `tap_card` simulates contactless card taps; Bluetooth receipt printers show
up in the receipts panel. Both need a small debug-build hook: see [docs/POS_HARDWARE.md](docs/POS_HARDWARE.md).

**Reach**
- `infinitebuild doctor`: checks the whole setup and says how to fix anything missing.
- `infinitebuild connect`: adds InfiniteBuild to Cursor, Codex, Windsurf, VS Code, Gemini CLI and the Claude app.
- `infinitebuild mcp --http --host 0.0.0.0`: share one Mac of devices with your team (token required).
- `infinitebuild share --devices 0 --minutes 30 [--public]`: a view-only live link for a client or teammate.
- `file_bug ... to=github|linear`, `infinitebuild export-maestro` for teams on Maestro.
- Claude Code asks you before it files a bug or makes a public share link, even with tools pre-approved.

## The build-and-verify loop (start here)

InfiniteBuild exists to make building and testing apps fast. After every code change Claude calls one tool:

- **`verify`** updates the app on every device (a JS change reloads in about a second, it only builds for
  native changes), runs your tests **sharded across devices in parallel**, and returns one short report.
  If something fails, the first failure is already **diagnosed**.
- **`diagnose`** shows everything about a failure in one call: screenshot, on-screen text (incl. React Native
  red screens), the crash **mapped to your source file and line**, error logs and failed API calls.
- **`record_flow` / `save_flow`** turn what Claude just did on a device into a YAML regression test.
- **Self-healing tests**: a renamed button doesn't break the suite; the run says what it healed and
  `apply_heals` fixes the test files.
- **`infinitebuild watch ./app`**: save a file, the app updates and the affected tests rerun; the result shows
  in the dashboard.
- **`bug_hunt`**: every device explores or stress-tests the app at once; you get unique crashes with source
  lines and how to reproduce them.
- The playbook ships with the MCP server, and `infinitebuild init-agent ./app` adds it to your app's CLAUDE.md.

See [docs/AGENT_PLAYBOOK.md](docs/AGENT_PLAYBOOK.md).

## 1. What you need

**For many devices**, use a Linux server (x86_64 or ARM64):

| Devices | CPU | RAM | Disk |
|---|---|---|---|
| 4 | your Mac / laptop | 16 GB | 20 GB free |
| 10 | 8 cores | 16 GB | 60 GB NVMe |
| 50 | 24–32 cores | 64 GB | 150 GB NVMe |
| 100 | 48–64 cores | 128 GB | 250 GB NVMe |

These assume lean mode (section 12), which is on by default: plan on about 1 GB RAM and 0.5 vCPU per idle device. Run `infinitebuild usage` to see your real numbers.
Tip: an **ARM64 server** runs Android apps natively. On x86 servers, apps that only ship ARM code need a translation layer (see redroid's docs on `libndk`/`libhoudini`).

**On your Mac:** use `--backend avd`. An Apple-silicon Mac can comfortably run about 8–15 headless emulators. Redroid (the Docker backend) needs a Linux kernel with binder, so it doesn't run on macOS Docker Desktop.

## 2. Install

**Linux server (recommended):**
```bash
git clone <this repo> infinitebuild && cd infinitebuild
./scripts/setup_linux.sh          # docker, adb, binder module, python env, chromium
~/.infinitebuild-venv/bin/infinitebuild up phone:10
~/.infinitebuild-venv/bin/infinitebuild status
```

**Mac, one command (4 phones by default):**
```bash
cd ~/Desktop/infinitebuild && ./scripts/start_mac.sh        # or: ./scripts/start_mac.sh 2 tablet
```
It installs what's missing, creates the emulator image, saves the fast-boot snapshot, starts the devices and opens the dashboard.

**The Mac app:** `start_mac.sh` also builds **InfiniteBuild.app** in `~/Applications` and opens it. After that, you never need Terminal:
- **Open it from the Dock or Launchpad.** It starts the dashboard and, if no devices are running, your usual set (the one you first started, e.g. `phone:4`; change `autostart` in `~/.infinitebuild/config.json`).
- It has its own window (no browser tab), plus a **Devices** menu and a **menu-bar icon**: add a phone / tablet / kitchen display / POS / iPhone, stop all devices, quit (keeping devices running or stopping them).
- Closing the window minimizes it to the Dock; InfiniteBuild keeps running. Logs: `~/.infinitebuild/app.log`.
- Rebuild after updating InfiniteBuild: `bash scripts/build_mac_app.sh`.

**Mac / Windows by hand (official emulator, headless):**
```bash
pip install -e .
python -m playwright install chromium
python3 -m venv ~/.infinitebuild-mitm && ~/.infinitebuild-mitm/bin/pip install mitmproxy   # API capture (own environment)
# create one AVD once (Android SDK command-line tools):
sdkmanager "system-images;android-34;google_apis;arm64-v8a"      # x86_64 on Intel/Windows
avdmanager create avd -n fleet -k "system-images;android-34;google_apis;arm64-v8a" -d pixel_7
infinitebuild prepare --avd fleet    # cold boots ONCE, turns off animations, saves the fast-boot snapshot
INFINITEBUILD_BACKEND=avd infinitebuild up phone:8 --watch
```
Use **google_apis** images (not "Google Play") so the emulators are rooted. API capture, locale switching and snapshots need root.

## 3. Connect Claude

Claude Code:
```bash
claude mcp add infinitebuild -- ~/.infinitebuild-venv/bin/infinitebuild mcp
# fleet on a remote server? run it over SSH:
claude mcp add infinitebuild -- ssh you@fleet-server ~/.infinitebuild-venv/bin/infinitebuild mcp
```
Claude Desktop (`claude_desktop_config.json`):
```json
{ "mcpServers": { "infinitebuild": { "command": "ssh",
  "args": ["you@fleet-server", "/home/you/.infinitebuild-venv/bin/infinitebuild", "mcp"] } } }
```
The MCP server also starts the **dashboard** on port 8787. On a remote server, open it with `ssh -L 8787:localhost:8787 you@fleet-server`, then go to http://localhost:8787.

**OpenAI Codex** (CLI, IDE extension, and the ChatGPT desktop app, which share Codex's settings):
```bash
infinitebuild connect-codex
```
or by hand: `codex mcp add infinitebuild -- ~/.infinitebuild-venv/bin/python -I -m infinitebuild mcp`
(Windows: `%USERPROFILE%\.infinitebuild-venv\Scripts\python.exe`). Restart Codex and check with `/mcp`.
Every tool, policy profile, approval, the audit log and the kill switch work the same as with Claude.
ChatGPT in the browser can't start programs on your computer, so it isn't supported.

Then ask Claude things like:
- *"Start 40 phones, 20 tablets, 10 Sunmi T2s and 5 desktop browsers."*
- *"Install app-debug.apk everywhere, turn on API capture, and place an order on all of them. Which API calls failed?"*
- *"Explore com.platterpos.owner and write tests for every screen."*
- *"Put devices 0–9 in Arabic and screenshot the menu screen. Is anything broken in right-to-left?"*
- *"Make /api/payments return 402 and show me what the checkout screen does."*
- *"Load test the order flow on 50 devices against staging. Where does latency climb?"*

## 4. Device types

```bash
infinitebuild up phone:60,tablet:20,pos:5,sunmi-t2s:5,sunmi-v2pro:10
```
| Profile | Screen |
|---|---|
| `phone`, `phone-small` | 1080×2400, 720×1600 |
| `tablet`, `tablet-land` | 1600×2560 |
| `pos` (14″ counter), `kds` (kitchen display) | 1920×1200, 1920×1080 |
| `sunmi-t2s`, `sunmi-t2mini`, `sunmi-d2s`, `sunmi-d3mini`, `sunmi-v2pro`, `sunmi-v2s`, `sunmi-p2pro`, `sunmi-k2` | Each model's screen size, and the device reports itself as `SUNMI <model>` |
| `web-desktop`, `web-laptop`, `web-ipad`, `web-iphone`, `web-android` | Headless Chrome (start these from Claude or the dashboard) |

**Sunmi notes:** sizes are approximate, so check your exact model and edit `infinitebuild/profiles.py`. The emulators reproduce the screen and the device identity, **not the hardware**: the built-in printer, scanner, card reader and the T2's second customer display are not emulated. Code that calls Sunmi's printer service will find no printer, so stub it in debug builds or test printing on one real device.

## iOS simulators (macOS)

Install **Xcode** (Mac App Store; first launch: Settings > Components > add the iOS platform). `scripts/start_mac.sh` then installs [idb](https://fbidb.io), which InfiniteBuild uses for taps, typing and live video. After that, iPhones and iPads appear in **+ Add devices** next to the Android devices:

```bash
infinitebuild up ios-iphone:2,ios-ipad:1      # also: ios-iphone-pro, ios-iphone-pro-max, ios-iphone-se, ios-ipad-pro, ios-ipad-mini
```

- Screenshots, taps, swipes, typing, the UI tree, YAML tests, crash reports, GPS, dark mode and live video all work the same as on Android. Device names and the `devices` selectors work too.
- **Push notifications without APNs:** Claude's `ios_push` tool delivers a push straight into a simulator app, with no certificates needed.
- **Install:** drag a zipped simulator `.app` (or a simulator `.ipa`) onto an iOS tile, or `simctl install` it yourself. App Store / TestFlight builds don't run on simulators.
- **Not available on iOS:** resizing the screen (start a different model instead), system language switching, performance stats and API capture (iOS simulators use your Mac's network). These are on the roadmap.

## 5. Tests (YAML)

```yaml
name: Place an order
app: com.platterpos.owner
apk: ../app/build/outputs/apk/debug/app-debug.apk   # optional
steps:
  - launch
  - wait_for: "Menu"
  - tap: "Chicken Shawarma"           # by visible text
  - tap: {id: "add_to_basket"}        # by resource id (web: CSS selector)
  - tap: {xy: [540, 1900]}            # by coordinates
  - type: "no onions"
  - key: ENTER
  - swipe: [540, 1800, 540, 600]
  - assert_text: "Basket (1)"
  - assert_no_text: "Error"
  - visual: basket                    # visual regression vs approved baseline
  - network: slow3g                   # good|wifi|4g|3g|slow3g|edge|flaky|offline
  - mock: {match: "/api/pay", status: 402, body: {error: "declined"}}
  - unmock
  - location: [25.0805, 55.1403]      # fake GPS
  - screenshot: done
```
```bash
infinitebuild run tests/order.yaml                 # all devices in parallel
infinitebuild run tests/order.yaml --devices 0-9
infinitebuild load tests/order.yaml --iterations 10 --ramp 30
infinitebuild ci tests                             # junit.xml + summary.md, exit 1 on failure
```
Every run reports, for each device: pass/fail, the step that failed, **crashes and freezes** (with the stack trace), **failed API calls**, visual changes, and screenshots. A crash fails the test even when every step looked fine.

## Restaurant & POS testing

**Virtual receipt printer.** InfiniteBuild runs a fake ESC/POS network printer, the raw "port 9100" protocol used by Epson, Xprinter, Rongta and most kitchen printers. Set your app's network printer to:

| Devices | Printer address |
|---|---|
| Official emulator (Mac) | `10.0.2.2 : 9100` |
| Docker devices (Linux) | `172.17.0.1 : 9100` (the Docker bridge) |
| iOS simulators / web | `localhost : 9100` |

- Every receipt shows up in the dashboard's **🧾 Receipts** tab, drawn like real paper: text styles, sizes, alignment, QR codes, barcodes, logos, cuts. Claude reads it with `receipts`.
- It answers printer status checks (so apps that ask "are you online?" carry on) and records **cash-drawer** kicks.
- Ports `9101, 9102, …` are tied to fleet devices 0, 1, …, so you can tell which device printed what.
- Not covered: Sunmi's *built-in* printer (that needs a companion Android app; it's on the roadmap) and Bluetooth/USB printers.

**Multi-device scenarios.** One test drives several devices and times each hop:

```yaml
name: Order reaches the kitchen
app: com.platterpos.owner
roles: {customer: "Customer phone", kitchen: "Kitchen display", till: "Front till"}   # device names, serials or indexes
steps:
  - device: customer
    tap: "Place order"
  - mark: order placed
  - device: kitchen
    wait_for: {text: "Order #", timeout: 30}
  - mark: shown in kitchen            # report: "order placed → shown in kitchen: 2.4s"
  - device: till
    receipt: "TOTAL"                  # waits for a receipt containing TOTAL
  - drawer_opened: 5
  - repeat: {times: 50, every: 2.4, steps: [{device: customer, tap: "Place order"}]}   # rush hour: 50 orders in 2 minutes
```

**More steps:** `scan: "5012345678900"` (a USB/Bluetooth scanner typing the code; `{code, mode: sunmi}` sends the Sunmi handheld-scanner broadcast), `offline: 10` (airplane mode for 10 s, then back online: check nothing is lost or duplicated), `pay: declined` (`{provider: stripe|sumup|adyen|square, outcome: declined|insufficient_funds|expired_card|server_error|timeout|approved}`).

Claude has the same as tools: `scan_barcode`, `network_cut`, `payment_outcome`, `printer_info`, `receipts`.

## 6. Built-in API capture

`infinitebuild capture` (or the `api_capture_start` tool) sends each device's traffic through mitmproxy on its own port, so every call is tagged with the device that made it. The certificate is installed as a system certificate on rooted images (Android 14+ included). Web devices are always captured.

Claude's tools: `api_calls`, `api_call_detail` (headers and bodies; auth headers are redacted), `api_report` (each endpoint with call count, errors and p50/p95 latency; ids are collapsed to `:id`), `api_mock`, `network_conditions`.

**Certificate pinning:** apps that pin certificates will refuse the proxy. For your own apps, add a debug-only network security config so debug builds trust user certificates:
```xml
<!-- app/src/debug/res/xml/network_security_config.xml -->
<network-security-config><debug-overrides><trust-anchors>
  <certificates src="system"/><certificates src="user"/>
</trust-anchors></debug-overrides></network-security-config>
```
In React Native or Expo, set it through a config plugin or the debug manifest.

## PostHog analytics in your tests

If your app uses [PostHog](https://posthog.com), InfiniteBuild reads the events it sends from every
device (Android through API capture, web devices always; iOS simulators use your Mac's network, so not yet):

- **Test events stay out of your real analytics.** By default (`hold`), the app gets PostHog's normal
  "ok" and nothing leaves your computer. `infinitebuild posthog forward` sends them on as usual.
- **Assert on them** in a test:
  ```yaml
  - tap: Pay
  - assert_event: {name: checkout, properties: {amount: 12.5, currency: GBP}}
  - assert_no_event: payment_failed
  ```
- **Force feature flags** per device and test every variant side by side:
  `posthog_flags: {new-checkout: true}` in a test, or ask Claude ("put pricing-test on variant-b on
  half the phones"). Flags are patched into PostHog's `/flags` answer; everything else stays real.
- **Before/after reports** for tickets list analytics events that are new, no longer sent, or sent a
  different number of times, so a fix that silently breaks tracking is caught.
- Claude's tools: `analytics_events`, `analytics_flags`. CLI: `infinitebuild posthog events|flags|hold|forward`.
- Self-hosted PostHog or a reverse proxy: list its host names in `INFINITEBUILD_POSTHOG_HOSTS`.

All SDK formats are decoded: capture v1 (`/i/v1/analytics/events`), `/i/v0/e`, `/batch`, `/e`,
`/capture`, gzip, deflate, posthog-js `gzip-js` and base64.

### Turn a real user's session into a test

A customer hits a bug and PostHog recorded it. Turn that recording into a test:

```
infinitebuild posthog replay recording.json                    # exported from PostHog (⋯ → Export)
infinitebuild posthog replay <recording-id> --project 12345    # or fetch it: POSTHOG_PERSONAL_API_KEY
```

Each step becomes a test step:

- The first page becomes the test's URL, and later pages become `goto` steps.
- Clicks become `tap` steps. The selector is the element's id, `data-testid`, `aria-label` or visible text, so generated class names don't break the test.
- Typing becomes `type` steps.

Passwords and masked fields are never copied. They become `${account.replay.password}` placeholders, which you fill with `infinitebuild account set replay password …`.

Add the assertion that shows the bug (for example `assert_text: "Order placed"`), and the test reproduces it on every browser device. Claude can do the same with the `replay_to_test` tool. Fetching from PostHog counts as outbound, so it asks first. Web recordings only, for now.

## Usage statistics (off unless you turn them on)

InfiniteBuild can send anonymous usage statistics to help improve it: version, OS, how often each
tool ran, error types and a rough device count. **Never** code, apps, screens, traffic, file paths,
tests or tickets. Turn it on in the dashboard (📊 Usage stats) or with `infinitebuild telemetry on`
in a terminal; an AI agent can't turn it on. `infinitebuild telemetry show` prints exactly what the
next report holds. It's never sent under the `safe`/`locked` profiles, offline, or with `DO_NOT_TRACK=1`.

## 7. Everything Claude can do

**Fleet**
- `fleet_status`, `fleet_profiles`, `fleet_up`, `fleet_down`
- `state_save` / `state_load` start every device from a saved "logged in with test data" state in seconds

**See**
- `screenshot`
- `grid_screenshot`: up to 100 screens in one image
- `ui_tree`: exact buttons and coordinates
- `record_video`

**Act**
- `tap`, `tap_text`, `tap_all`, `swipe`, `type_text`, `press_key`, `open_url`
- Most of these work on many devices at once

**Device setup**
- `set_screen` (any profile)
- `set_location` (GPS, with preset places)
- `set_locale` (e.g. `ar-AE` for right-to-left)

**Apps**
- `install_apk`, `launch_app`, `shell`, `app_logs`, `crashes`
- `performance`: cold start time, memory, CPU, frame drops
- `notifications`
- `push_test`: a real FCM push, then a check that it appeared on screen

**API**
- `api_capture_start` / `api_capture_stop`
- `api_calls`, `api_call_detail`, `api_report`, `api_clear`, `api_mock`, `api_mocks`, `network_conditions`

**Debugging**
- `dev_mode`, `debug_overlay`, `debug_app`, `devtools_info`

**Google services and resources**
- `play_services_status`
- `fleet_usage`: measured RAM, CPU and disk per device
- `fleet_pause` / `fleet_resume`

**Testing**
- `run_test`, `load_test`, `visual_approve`
- `explore_app`: crawls the app, maps its screens and writes tests
- `chaos_test`: random input on every device, each with its own seed
- `file_bug`: a zip bundle plus an optional GitHub issue
- `run_ci`

## 8. Dashboard

- A live grid of every screen. Shift-click to select several devices.
- **Click a screen to control it.** Click to tap, drag to swipe, plus a text box, keys and a URL bar.
- **Mirror to selected:** every action goes to all the devices you selected at once.
- **Record:** your taps, swipes and typing become a YAML test, tapping by text where it can. It's saved in `tests/`.
- **API feed:** calls stream in live, colored by status. Click one to see its full detail.
- **Live video:** with up to 9 devices on screen, every tile is live video. With more, the focused device streams live and the other tiles refresh as snapshots. Android devices send H.264 from their built-in video encoder, which the browser decodes in hardware (WebCodecs in Chrome, Edge and Safari) at 30–60 fps for very little CPU. Web devices push frames only when the page changes. One encoder per device is shared by every viewer, and if a browser can't decode H.264 it falls back to snapshots.
- **Team logins:** set `INFINITEBUILD_USERS="you:pass1,phillip:pass2"`. The dashboard then listens on all interfaces and asks for a login. Put HTTPS in front of it (Caddy or nginx) before exposing it to the internet.

## 9. CI

`docs/examples/your-app-ci.yml` (copy it to `.github/workflows/` in **your app's** repo) runs the suite on each pull request using a self-hosted GitHub runner on the fleet server. It uploads the results and comments the pass/fail table on the PR. Change the "Build the app" step to match your build.

## 10. Google Play services on every device

Mac / official emulator: use **Google APIs** system images. They already include Play services and can still be rooted. Avoid **Google Play** images, which can't be rooted and so break HTTPS capture.

Linux / Docker: build a Google-services image once. It becomes the default for every profile (phones, tablets, POS and all Sunmi models):
```bash
infinitebuild build-image --gapps                         # Android 13 + MindTheGapps, verified, made default
infinitebuild build-image --gapps --arm-translation       # x86 server + ARM-only apps (uses Android 11)
infinitebuild gms                                         # Play services status on every device
infinitebuild image                                       # show / set the default image
```
`build-image` uses [redroid-script](https://github.com/ayasa520/redroid-script), which supports Android 8.1–13 (so not 14). It also switches off Google's setup wizard. It then boots one test device and checks that Play services is **installed, running and checked in with Google**. The check-in is what FCM push tokens depend on.

- **Push (FCM):** needs no Google sign-in. `push_test` sends a real FCM push with your Firebase service-account JSON (`pip install -e .[push]`) and confirms it appeared in the notification shade.
- **Play Store sign-in:** each device counts as uncertified and must be registered first. `build-image` prints the device ID to register at google.com/android/uncertified. Install your builds directly instead of through the Play Store.
- **Play Integrity:** it fails on all emulators. Turn it off in debug builds if your app blocks untrusted devices.
- **Licensing:** Google doesn't license its apps for these images. Use them for internal testing only; don't redistribute them.

## 11. Developer mode (on every device, automatically)

Every device boots with developer options and USB debugging on. It never sleeps, skips install verification, and keeps a 16 MB log buffer per log type so crashes aren't lost. Animations are off. (`dev_mode` re-applies all of this.)

| Claude tool | What it does |
|---|---|
| `debug_overlay` | `show_touches`, `pointer_location`, `layout_bounds`, `gpu_bars`, `overdraw`, `strict_mode_flash`, `dont_keep_activities` |
| `debug_app` | Mark the debug app. `wait_for_debugger` pauses it at launch until your IDE attaches |
| `devtools_info` | Chrome DevTools for web devices (port 9222), `chrome://inspect` for WebViews, `adb reverse` for Metro |

**Attach Android Studio or VS Code to a fleet device:** tunnel the device's adb port (`ssh -L 5600:localhost:5600 you@fleet-server`), run `adb connect localhost:5600`, and the device shows up in your IDE like a USB phone. Breakpoints, the layout inspector and the profiler all work.

## 12. Lean mode: less RAM and disk than Android Studio (on by default)

| | Android Studio emulator | InfiniteBuild (lean) |
|---|---|---|
| Disk per device | Its own multi-GB image + data | Shares **one** read-only base image and stores only what it changes (usually a few hundred MB). `ephemeral` mode: **0 disk** |
| System libraries in RAM | One copy per emulator | **One copy for all devices**: they're mapped from the shared image, so the kernel caches them once |
| Android mode | Full | **Android Go** (`ro.config.low_ram`): fewer background services, smaller caches |
| Memory limits | Fixed | 1 GB limit per device, a 600 MB soft reservation, and idle pages can move to compressed swap |
| Extras | Everything running | Apps a test device doesn't need are disabled at boot (Settings, WebView and Play services are kept) |
| Idle devices | Still using CPU | `pause` freezes them (0 CPU) and `resume` brings them back in about a second |
| Host | | KSM shares identical memory pages, and zram compresses idle memory (set up by `setup_linux.sh`) |

Resolution is **not** lowered: phones run at 1080×2400, and tablets and Sunmi devices at their real sizes.

```bash
infinitebuild lean                      # show settings (lean on, 1 GB, persistent storage)
infinitebuild lean --memory 900m        # tighter limit per device
infinitebuild lean --ephemeral on       # device data in RAM: zero disk, wiped when the device stops
infinitebuild lean off                  # full Android, 2 GB, 2 CPUs
infinitebuild usage                     # MEASURED RAM / CPU / disk per device
infinitebuild pause 127.0.0.1:5603,127.0.0.1:5604 ; infinitebuild resume
```
Expect roughly half the RAM of a stock device; `infinitebuild usage` gives your real numbers. Apps with heavy memory needs may need `--memory 1.5g`.

## 13. Push notifications

`push_test` sends through FCM HTTP v1 with your Firebase service-account JSON, then watches the device's notification shade. It needs a device with Play services (section 10). `post_test_notification` tests your notification UI without FCM.

## Fast app updates (seconds, not a rebuild every time)

After any code change, Claude calls `app_update` (or you run `infinitebuild update ~/code/your-app`). It picks the fastest path:

| What changed | What happens | Typical time |
|---|---|---|
| JavaScript / TypeScript (screens, styles, logic, API calls) | **Nothing is built or installed.** Metro pushes the change (Fast Refresh) and a reload goes to every device | ~1 s |
| `package.json` scripts or version only | Same as JS: not a native change | ~1 s |
| Native code (`android/`), a new native library, `app.json` plugins | Incremental debug build **for the emulator's CPU only**, then a **delta install** (`--fastdeploy`) on all devices at once | depends on the change; much faster than a full build |
| A device is missing the app | Installs on that device only; no build | a few seconds |
| Same APK already installed | Skipped | 0 s |

- It works with **bare React Native and Expo** (detected automatically). Expo projects without an `android/` folder get `expo prebuild` once.
- Metro starts automatically, and every device is connected to it (`adb reverse tcp:8081`).
- `infinitebuild optimize-gradle ~/code/your-app` adds fast-build settings to `android/gradle.properties`: daemon, parallel builds, build cache, configuration cache and incremental Kotlin. It only adds what's missing and lists each line it adds.
- Plain Kotlin/Java apps have no JS layer, so they always rebuild, but incrementally, for one CPU, with a delta install.

## Speed notes

- **Screenshots** pull raw pixels from the device and encode them on the host with SIMD-accelerated libjpeg-turbo, skipping Android's slow on-device PNG compression. It falls back to PNG automatically.
- **Visual checks** count changed pixels in C (Pillow) and save with fast PNG compression: about 0.07 s per 1080×2400 comparison.
- **Live streams** use the phone's own video encoder (`screenrecord --output-format=h264`), so there's nothing to install on the device. The stream restarts every 170 s because of Android's 3-minute limit; viewers don't notice because each segment starts with a key frame.

## Environment variables

| Variable | Default | |
|---|---|---|
| `INFINITEBUILD_BACKEND` | `redroid` | or `avd` |
| `INFINITEBUILD_REDROID_IMAGE` | `redroid/redroid:14.0.0-latest` | overrides the default set by `build-image` / `infinitebuild image` |
| `INFINITEBUILD_DEVTOOLS_PORT` | (off) | opens a Chrome DevTools port for web devices; any local program can drive it |
| `INFINITEBUILD_POSTHOG_HOSTS` | (empty) | extra PostHog hosts (self-hosted, reverse proxy) |
| `INFINITEBUILD_POSTHOG_MODE` | `hold` | `forward` sends test analytics events on to PostHog |
| `INFINITEBUILD_AVD` | `fleet` | AVD name for the avd backend |
| `INFINITEBUILD_PORT` | `8787` | dashboard port |
| `INFINITEBUILD_USERS` | (empty) | `user:pass,...`, turns on logins |
| `INFINITEBUILD_PROXY_PORT` | `8100` | first proxy port (one per device) |
| `INFINITEBUILD_FCM_SA` | (empty) | Firebase service-account JSON for `push_test` |
| `INFINITEBUILD_PUBLIC_URL` | (empty) | dashboard URL used for links in bug reports |

## Self-test (no emulators needed)

```bash
mkdir /tmp/dft && cd /tmp/dft
INFINITEBUILD_ADB=/path/to/infinitebuild/scripts/fake_adb.py INFINITEBUILD_HOME=/tmp/dft/home \
  python /path/to/infinitebuild/scripts/selftest.py
```
This runs 39 end-to-end checks against simulated Android devices, real Chromium and a real mitmproxy. `scripts/selftest_lean.py` covers lean mode, developer mode, Play services checks and pausing (instructions are at the top of the file).

## Limits worth knowing

- The stock redroid image has no Google Play services, so run `infinitebuild build-image --gapps` (section 10). Images with Google services top out at Android 13.
- Sunmi hardware (printer, scanner, NFC, second screen) is not emulated.
- HTTPS capture needs rooted images and apps that trust the debug certificate (see section 6).
- The official emulator's adb scan covers 64 instances. Beyond that, InfiniteBuild connects to each one explicitly, and that's handled automatically.
- Run load tests only against staging.
