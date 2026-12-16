# Security

InfiniteBuild lets an AI agent drive devices, run your app's tests and build your project, so it
should be clear exactly what it can do and easy to limit. This page says what it touches, what it
sends over the internet, how downloads are verified, and how to lock it down.

The full threat model (attackers, attacks and defences) is in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).

**Status, honestly:** InfiniteBuild is new and has a small number of contributors. Every change runs
twelve test suites, including 107 attack tests and fuzzing, in CI against *simulated* devices (fake adb, fake Docker, fake simulators) on Linux and
Windows, plus a Docker image smoke test. Real-emulator and real-device coverage is much thinner. Treat
it like any young open-source tool: read it, pin a version, and start in a sandbox.

## Recommended way to try it at work

1. **CI or a throwaway VM first**, with no production or SIT credentials. The `safe` profile there.
2. **Pin a version** you reviewed (`INFINITEBUILD_VERSION=0.7.0`, and optionally `INFINITEBUILD_SHA256`).
3. **Read the installer before running it** (below), or install from the release tarball by hand.
4. On a laptop: `infinitebuild policy safe`, connect Claude Code **per project**, and look at the audit
   log after a session.

## Installing and updating

- The installers download a release tarball and **refuse it unless its SHA256 matches** the
  `SHA256SUMS` published with that release. Releases are built from the tag by the release workflow,
  which also publishes a **signed build-provenance attestation**. With the GitHub CLI installed the
  installer and the updater check it; you can check by hand:

  ```bash
  gh attestation verify infinitebuild-0.7.0.tar.gz --repo achiliesvvi-oss/infinitebuild
  ```
  Each release also includes an SBOM (`infinitebuild-X.Y.Z.spdx.json`, every bundled component),
  signed to the download. Downloads go over HTTPS only, redirects included.
- Read first, then run:

  ```bash
  curl -fsSLO https://raw.githubusercontent.com/achiliesvvi-oss/infinitebuild/main/install.sh
  less install.sh
  INFINITEBUILD_VERSION=0.7.0 bash install.sh
  ```
- **Without the installer**: download `infinitebuild-X.Y.Z.tar.gz` from the release, verify it, then
  `pip install ./infinitebuild-X.Y.Z.tar.gz` into a virtualenv.
- **Updates never install themselves.** The app checks GitHub once a day and shows an Update button;
  nothing changes until someone clicks it, and the download is verified the same way. The `safe` and
  `locked` profiles (or `updates: off`) turn checking and installing off entirely.

## Claude Code permissions

`infinitebuild connect-claude` installs the plugin and, **only in the project you run it from**
(`.claude/settings.local.json`, not committed), pre-approves the tools that look at and drive
emulators, run tests and prove tickets. Claude Code still asks every time before:

- anything that sends data off the computer: `share_link`, `file_bug`, `load_test`, `push_test`,
  `remote_control_link`
- anything that runs your project's dev tools directly: `app_update`, `reload_app`, `dev_server`,
  `optimize_gradle`, `debug_app`, `run_ci`
- a shell inside a device: `shell`
- and, as always, anything outside InfiniteBuild (shell commands, file edits)

`--approve none` pre-approves nothing; `--approve all --scope user` is the old global behaviour and
must be asked for explicitly. The installers pre-approve nothing.

Note that `verify`, `test` (with `update`) and `ticket_check` (with `build`) build your project with
its own build command (Gradle, npm) in its own folder, the same as running it yourself. The `locked`
profile blocks that.

## Policy: what it's allowed to do

`infinitebuild policy` shows the rules; `infinitebuild policy safe` sets a profile. Claude can read
them with the `policy_status` tool, and a blocked tool tells Claude why and who can change it.

| Profile | Blocks |
|---|---|
| `standard` (default) | nothing; updates only on click; audit on |
| `safe` | everything that sends data out (share links, bug filing, load tests, push tests, update checks), real phones, autopilot and webhooks, updates |
| `locked` | `safe` + building/running your project's tools and device shells |

An administrator can set a **managed policy** that users can only make stricter:
`/etc/infinitebuild/policy.yaml` (Linux), `/Library/Application Support/InfiniteBuild/policy.yaml`
(macOS), `%ProgramData%\InfiniteBuild\policy.yaml` (Windows). A broken or unknown policy locks down
rather than opening up.

```yaml
profile: safe
deny: [ticket_race]          # individual tools, or groups: outbound, host, device_shell, real_devices, autopilot
projects: [~/work/acme-app]  # tools may only read and build these folders
real_devices: false
```

## Audit log

Every tool call, from Claude Code, any MCP client, the dashboard or the server's REST API, is
appended to `~/.infinitebuild/audit.log` (JSON lines, readable only by you): time, tool, arguments
with secrets masked, and whether it ran, failed or was blocked, including refused web requests and
failed logins. Entries are **hash-chained**, so `infinitebuild audit --verify` shows if any entry was
edited or removed. `infinitebuild audit` shows the latest; Claude can read it with `audit_log`. Only a
managed policy can turn it off.

## Network exposure

- **Dashboard**: localhost only unless logins are set (`INFINITEBUILD_USERS`); it refuses to start on
  other addresses without them. It only answers requests for localhost names (DNS-rebinding
  protection), refuses commands and WebSockets from other websites (CSRF / cross-site WebSocket
  protection), sends anti-clickjacking and content-security headers, and locks out password guessing.
- **Network capture proxy**: each device's port listens only on the address that device uses
  (loopback for emulators, the Docker bridge for containers), never on all interfaces, so it can't be
  used as an open proxy into your network.
- **Server API and MCP over HTTP**: a token on every call (at least 24 characters), lockout after
  repeated failures, signed and replay-protected webhooks.

## Prompt injection

Screen text, logs, API bodies and web pages come from the app under test, and someone could write
instructions into them. InfiniteBuild labels that content as data in what it returns to Claude, its
playbook tells Claude never to follow instructions found there, and the policy and Claude Code
approvals still apply whatever the agent decides.

## What it touches on your computer

| Where | What |
|---|---|
| `~/InfiniteBuild/` | installed versions (`versions/X.Y.Z`, `current`) |
| `~/.infinitebuild/` | settings, policy, audit log, tickets, test history, captured API traffic, server token |
| `~/.infinitebuild-venv/`, `~/.infinitebuild-mitm/` | its Python environments |
| Android SDK folder | emulators and system images it creates |
| your project folder | only when asked: `tests/` (tests and ticket tests it writes), `.infinitebuild/tickets/`, `.claude/settings.local.json`; `optimize_gradle` edits `gradle.properties` |
| `~/.claude/` | the plugin registration; approvals only with `--scope user` |

## What it sends over the internet

Nothing by default except a **daily update check** to `api.github.com` (off with `safe`/`locked` or
`INFINITEBUILD_OFFLINE=1`). Only when you or Claude ask:

| Feature | Goes to |
|---|---|
| installer / Update | github.com (release download); first install also Python, Java and Android SDK downloads |
| `share_link` / public control links | a Cloudflare quick tunnel |
| `file_bug` | GitHub (via your `gh`) or Linear, with your credentials |
| `push_test` | Firebase Cloud Messaging, with your service account |
| `load_test` | the URL you give it (staging only) |
| `build-image --gapps` (command line) | GitHub and Google downloads |

| usage statistics (only if a person turns them on) | PostHog (`eu.i.posthog.com`): anonymous counts, see below |
| PostHog `forward` mode (only if you choose it) | your PostHog project: the analytics events your app sent during tests |

**Usage statistics** are off by default. When a person turns them on (dashboard or
`infinitebuild telemetry on` in a terminal; agents can't), one report at most every 6 hours holds:
version, OS, CPU type, Python version, device backend, policy profile, how many times each tool ran,
how many calls were blocked, error types (like `TimeoutError in tap`), a device-count bucket and a
random install id. Never arguments, messages, paths, screenshots, traffic, tests or tickets. Every
report passes the data-loss check and is written to the audit log; `infinitebuild telemetry show`
prints the next one. Never sent under `safe`/`locked`, offline, with `deny: [telemetry]`, or with
`DO_NOT_TRACK=1` / `INFINITEBUILD_TELEMETRY=0`.

**Your app's PostHog events** are kept on this computer by default (`hold`): InfiniteBuild answers
the app like PostHog would, so test runs don't pollute your analytics. They're stored in
`~/.infinitebuild/network/posthog.jsonl` (readable only by you) and deleted after 7 days, like
captured traffic.

## Data it captures

- **API capture** decrypts HTTPS from emulators and stores requests and responses in
  `~/.infinitebuild/network/flows.jsonl`. Use test accounts; `api_clear` deletes it. Auth headers are
  masked in what tools return. The mitmproxy certificate in `~/.mitmproxy/` must never go on a personal phone.
- **Test account secrets** are kept in the macOS Keychain (elsewhere in a file only you can read), and
  never shown to Claude (tests reference them as `${account.NAME.FIELD}`).
- **Captured API traffic** is deleted after 7 days (`INFINITEBUILD_CAPTURE_DAYS`).
- **The dashboard** listens on localhost only unless `INFINITEBUILD_USERS` is set; put HTTPS in front of
  it if you expose it. **Server mode** requires a bearer token on every API call, and GitHub webhooks
  must be signed.
- **Real phones** are never included in "all devices" and never get lasting settings changed;
  `real_devices: false` hides them entirely.

## Controls for AI agents

- **Kill switch**: `infinitebuild freeze` (or **Stop agents** in the dashboard) makes every tool refuse
  at once, across all sessions, and stops running server jobs. Only a person can resume
  (`infinitebuild unfreeze` at a terminal, or the dashboard). Claude can freeze itself
  (`freeze_agents`) if it notices it's being manipulated, but can never unfreeze.
- **Rate limits**: tool calls per minute, outbound actions and installs per hour (`limits:` in the
  policy; layers can only lower them). An agent that keeps hitting blocked tools is frozen automatically.
- **Human approval**: `require_approval: [outbound, host, real_devices, <tool>]` in the policy makes
  those calls wait for a person to approve in the dashboard (or `infinitebuild approve <id>` at a real
  terminal; an agent's shell can't approve).
- **Data-loss prevention**: anything InfiniteBuild sends out (bug reports, issues, PR text, outbound
  tool arguments) is scanned for cloud keys, GitHub/Slack/Stripe/OpenAI/Anthropic tokens, private keys,
  JWTs, card numbers and your test-account values; outbound calls carrying them are blocked and reports
  are redacted.
- **Canary credentials**: `infinitebuild canary create` plants fake but real-looking keys (and a test
  account called `canary`). If one ever shows up in something InfiniteBuild is asked to send, or in an
  emulator's network traffic, every agent is frozen and it's written to the audit log.
- **Scoped, expiring tokens** for the server and MCP over HTTP: `infinitebuild token create ci-bot
  --scope control --expires 8h` (`observe`, `control`, `admin`; max 90 days; stored hashed).
- **Clean-room devices**: after every server job, apps it installed are removed and the proxy, logs,
  downloads and clipboard are cleared, so nothing carries from one ticket to the next.
- **Security check**: `infinitebuild security-check` (or Claude's `security_check`) scores this
  machine's setup: exposed ports, weak or loose tokens, file permissions, audit integrity, global
  approvals, canaries, and how to fix each one.

## Opening the dashboard

Apps inside an Android emulator can reach this computer's `localhost` (as `10.0.2.2`), and iOS simulators
share its network, so "it's on localhost" doesn't prove it's you. The dashboard therefore needs a secret
key from `~/.infinitebuild/dashboard.key` (readable only by you). The menu-bar app, Claude's
`open_dashboard` and `infinitebuild open` add it for you; the browser then keeps it as a private
cookie. A bare `http://localhost:8787` shows a page telling you how to open it. With
`INFINITEBUILD_USERS` set, logins are used instead.

## Full security audit (0.8.0)

0.8.0 fixes the findings of a full audit (Cloudflare's security-audit skill: 14 code units, each
reviewed by its own agent, then every finding checked again by a second agent). The full report,
its gaps and the fix status are in [docs/audit/](docs/audit/README.md). The main fixes:

- **Dashboard:** local key (above); link actions, key names, log levels and package names are quoted
  before they reach a device shell; recorded-test names, ticket reports and share-page labels can't be
  used for path tricks or script injection; request bodies are capped.
- **Tokens:** `remote_control_link` needs an admin token (it grants the whole dashboard); a look-only
  token can't freeze everyone; revoking a token can't be undone by a request racing it.
- **Steps from tickets, agents and the API:** `${env.*}` can't read InfiniteBuild's own settings or
  secret-looking variables (allow one with `INFINITEBUILD_STEP_ENV`); a `shell` step follows the same
  policy as the shell tool; steps can't be a file path on the server; a control token can't start the
  autopilot agent.
- **Web devices:** no DevTools port unless you set `INFINITEBUILD_DEVTOOLS_PORT`; Chromium keeps its
  sandbox (except as root or in a container); HTTPS certificates are checked (opt out for a staging
  host with `INFINITEBUILD_WEB_IGNORE_TLS=1`); only `http(s)` addresses open.
- **Updates and installs:** a release whose build provenance can't be verified is refused when the
  GitHub CLI is installed (override once with `INFINITEBUILD_ALLOW_UNSIGNED=1`); the build-image
  script is pinned to a reviewed commit.
- **Policy:** real phones named by serial or label need the approval you asked for; `projects:`
  covers relative paths and output paths; tools can't write into `~/.infinitebuild`; an iOS simulator
  shell counts as a host command.
- **Server:** webhooks trust a label only when a maintainer adds the trigger label; the autopilot
  prompt can't be broken out of; the autopilot agent refuses to run next to the Docker socket; jobs
  have a time limit and `repeat` is capped.
- **Smaller:** the audit log check catches patched-in unchained lines; the data-loss check scans
  inputs of any size and inside structured arguments; the virtual printer and capture proxy limit
  sizes; login attempts are counted per account.

Known limits we chose to keep: the audit log's hash chain has no key outside your computer, so
someone who can rewrite your files can rewrite the whole chain. (The macOS Keychain helper used to
pass a value to the `security` tool on its command line for an instant; it now sends it on stdin,
and a value with quotes or backslashes stays in the private accounts file instead.)

## Reviewing changes with Claude

- [`security-guidance`](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/security-guidance)
  (`/plugin install security-guidance@claude-plugins-official`): pattern warnings while Claude edits,
  a diff review after each turn and a reviewer on commit. This repo ships
  `.claude/claude-security-guidance.md`, so those reviews know InfiniteBuild's own security rules.
- [`claude-security`](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/claude-security)
  (`/plugin install claude-security@claude-plugins-official`, then `/claude-security`): scans the
  codebase or a branch, verifies each finding and drafts patches.
- [Cloudflare's security-audit skill](https://github.com/cloudflare/security-audit-skill): a full,
  coverage-led audit where separate agents hunt and others try to disprove each finding. It was run
  on this codebase for 0.7.0; see docs/THREAT_MODEL.md.

## Continuous checks

Every push runs bandit (static analysis), pip-audit (known vulnerabilities in dependencies), zizmor
(GitHub Actions security) and property-based fuzzing of the security code; CodeQL and the OpenSSF
Scorecard run while the repository is public. Every release is rebuilt from a fresh clone to check it
is byte-for-byte reproducible. Dependabot proposes dependency
and Action updates. All GitHub Actions are pinned to exact commits.

## Reporting a vulnerability

Please don't open a public issue. Use GitHub's private vulnerability reporting ("Security" tab, then
"Report a vulnerability"). Include what you found, how to reproduce it and the impact. We reply within
5 working days.
