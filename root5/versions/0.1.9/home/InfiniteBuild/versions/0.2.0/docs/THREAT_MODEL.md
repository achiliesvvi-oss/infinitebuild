# Threat model

What InfiniteBuild protects, who it protects it from, and how. Each defence has an attack test in
`scripts/selftest_safety.py` (run on every change in CI) unless marked otherwise.

## What's worth protecting

1. **Your computer and network**: InfiniteBuild runs on a developer laptop or server that may have
   source code, credentials and access to internal (SIT/staging) networks.
2. **Control of the devices**: whoever controls them can install apps, read screens and see captured
   API traffic (which can include tokens and personal test data).
3. **Secrets**: test-account passwords, the server token, webhook secrets.
4. **The software you install**: a tampered release would run with your permissions.
5. **The AI agent's judgement**: text from the app under test reaches Claude.

## Who might attack, and what stops them

| Attacker | Attack | Defence |
|---|---|---|
| A website you visit | Sends commands to the dashboard on localhost (CSRF), opens its WebSocket to watch or drive devices, or reads it through DNS rebinding | Host allowlist (localhost names only), Origin + Sec-Fetch-Site checks on every state-changing request and WebSocket, cross-site reads refused; `SameSite=Strict` session cookie; CSP, `frame-ancestors 'none'`, `X-Frame-Options: DENY` against clickjacking |
| Someone on the same Wi-Fi / office network | Uses the network-capture proxy as an open proxy into internal networks; sends jobs to the receipt printer; reaches the dashboard | Proxy ports listen only on the address each device uses (loopback, or the Docker bridge), never all interfaces, with mitmproxy's own open-proxy guard on; printer on loopback/bridge only; the dashboard refuses to listen beyond localhost without logins |
| Someone who can reach the server API | Guesses the token; floods it | Bearer token on every call (≥ 24 characters enforced for the server API), constant-time comparison, lockout after repeated failures, request-size limits |
| Someone who can send to the webhook | Forges or replays a GitHub delivery to start the autopilot agent | HMAC-SHA256 signature required, replayed delivery IDs ignored, label filter, autopilot off unless configured and off in `safe`/`locked` |
| A stranger who opens a GitHub issue | Writes instructions into the issue to steer the autopilot agent | New issues count only from the owner, members or collaborators (or once a maintainer labels them); the ticket is fenced off in the agent's prompt as untrusted text it can't close |
| A REST caller with a valid token | Uses crafted ticket/job IDs or project paths to read or write outside InfiniteBuild's folders | IDs must match InfiniteBuild's own format before any path is built; projects limited to the folders the server was given (`INFINITEBUILD_PROJECTS`) |
| A compromised or prompt-injected agent | Makes InfiniteBuild send data out, run host commands or touch a real phone | Policy profiles block tool groups (outbound, host, device shell, real devices); per-project Claude Code approvals ask before outbound/host/shell tools; every call audited |
| The app or web page under test | Puts instructions in screen text, logs or API bodies to steer the agent (prompt injection); crafted UI XML | Tool answers containing app content are labelled as data, the agent playbook says never to follow them; XML with DTD/entity declarations refused |
| An agent that's been prompt-injected or goes rogue | Floods devices, tries tool after tool until something works, or quietly sends secrets out | Rate limits; automatic freeze after repeated blocked calls; data-loss checks on everything outbound; canary credentials that freeze everything if they move; optional human approval for risky groups; a kill switch only a person can release |
| A leaked API token | Uses it for everything, forever | Scoped tokens (observe/control/admin), expiry (≤ 90 days), instant revocation, stored hashed |
| One ticket's job | Leaves an app, proxy setting or data on a device for the next ticket | Clean-room cleanup after every server job |
| The autopilot agent itself | Reads the server's secrets from its environment | Secrets (tokens, cloud keys, passwords) removed from its environment; only names you allow are passed |
| Someone who gets a release download changed (mirror, network, compromised account) | Ships modified code | SHA256 checked against `SHA256SUMS`; signed build-provenance attestation from the release workflow (checked when `gh` is installed, and a failed check stops the install); HTTPS-only downloads including redirects; archive extraction with path and file-type filters; updates only on click; version pinning |
| Someone who changes the repository's CI | Injects code into the release build | Actions pinned to commit SHAs, least-privilege workflow permissions, tag names never spliced into shell commands, credentials not persisted in checkouts; workflows linted by zizmor in CI |
| Someone with access to your files later | Reads secrets or covers tracks | `~/.infinitebuild` is 0700 and secret files 0600; test-account values in the macOS Keychain; captured API traffic deleted after 7 days; audit log hash-chained (edits and deletions show in `infinitebuild audit --verify`; the chain has no outside key, so someone who can rewrite all your files can rewrite it) |
| A vulnerable dependency | Known CVEs in libraries | Minimum safe versions, pip-audit and bandit in CI, Dependabot, CodeQL, OpenSSF Scorecard; SBOM attached to every release |

## Out of scope / known limits

- **A local user with your account**: can do anything you can, including editing the audit log
  (the hash chain shows edits in the middle; truncating the end isn't detectable without an
  external copy; ship the log elsewhere if you need that).
- **Rooted emulators and the mitmproxy CA**: emulators are rooted to install the capture certificate;
  never install that certificate on a personal phone.
- **Your own build scripts**: `verify`/`test`/`ticket_check` run your project's Gradle/npm build, which
  can run any code in your repository. The `locked` profile blocks this.
- **Real-device coverage of these defences is limited** (not tested in CI): the Keychain on macOS, the
  Docker bridge binding on Linux, the Windows tray app.

## Reporting

Private vulnerability reporting on GitHub (Security tab). See [SECURITY.md](../SECURITY.md).

## Added after the 0.8.0 audit

| Attacker | What they try | Defence |
|---|---|---|
| An app inside an emulator or simulator | Uses the dashboard on this computer's localhost; drives an open browser DevTools port | Dashboard needs a key from `~/.infinitebuild/dashboard.key`; no DevTools port unless you turn it on |
| A control-scope token | Gets admin powers through a control link, `${env.*}` in steps, `shell` steps, file-path steps or autopilot | Each of these needs admin or follows the same policy as the matching tool |
| A web page under test | Escapes the renderer; reads files through `file://` | Chromium sandbox on; only `http(s)` pages; certificate checks on |
| The app under test (printer) | Sends a tiny print job that renders as a giant image | Size limits on jobs, rendered height and stored receipts |
| A stranger on GitHub | Labels their own issue to start the autopilot agent | Only the trigger label, added by someone other than the author, counts |

