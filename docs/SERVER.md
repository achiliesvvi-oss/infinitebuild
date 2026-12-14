# InfiniteBuild on a server

Run InfiniteBuild on a Linux server so AI agents (and CI) can prove their fixes on real emulators,
with nobody watching.

## The loop it runs

1. **A ticket comes in**: a GitHub issue (webhook), an API call, or an agent's `ticket_open`.
   InfiniteBuild works out if it's a bug, a gap in an existing feature or a new feature, pulls out the
   "done when" criteria, and finds similar past tickets with how they were fixed.
2. **Before**: the agent gives the steps to the screen plus what should be true. They run on every
   device; screenshot and screen text after every step, crashes, failed API calls. For a bug they must
   fail now; that failure is the proof the test catches it. If they pass everywhere, InfiniteBuild hunts
   conditions where they fail: slow network, dark mode, large text, landscape, right-to-left. The other
   tests are recorded too, as a baseline. `shrink` cuts a long reproduction to the steps that matter.
3. **The agent builds the fix.**
4. **After**: fresh devices, the new build, the ticket test (it must pass), every condition, the whole
   suite (a test that passed before and fails now is a regression; one that was already failing isn't
   blamed), screenshots compared step by step, crashes, API errors and speed against before, and
   optional repeat runs so a lucky pass doesn't count.
5. **Verdict**: PASS/FAIL, a confidence score, a one-file HTML report with before and after side by
   side, a pull request description and JUnit XML. Failed attempts are counted; after the limit
   (`INFINITEBUILD_MAX_ATTEMPTS`, default 5) the ticket says it needs a human.
6. **Memory**: closing a ticket records what fixed it; the next similar ticket starts with that hint.

Two candidate fixes? `race` checks both at once on separate devices and ranks them.

## Start it

### Docker (Linux)

The host needs the binder module so Android can run in containers:

```bash
sudo modprobe binder_linux devices="binder,hwbinder,vndbinder"
export INFINITEBUILD_SERVER_TOKEN=$(openssl rand -hex 24)
APP_DIR=/srv/your-app docker compose -f deploy/docker-compose.yml up -d
docker compose -f deploy/docker-compose.yml exec infinitebuild infinitebuild up phone:4,tablet:2,sunmi-t2s:1
```

Use a machine with KVM or binder support: bare metal or a cloud instance with nested virtualisation,
not the smallest shared VMs. iPhone simulators need a Mac (a Mac mini or a Mac cloud instance) running
the normal Mac install; web browsers run anywhere.

### Without Docker

Install as usual (`curl -fsSL .../install.sh | bash`), start devices with `infinitebuild up phone:4`,
then:

```bash
infinitebuild serve --host 0.0.0.0 --port 8791
```

The token is printed on start and kept in `~/.infinitebuild/server_token` (or set
`INFINITEBUILD_SERVER_TOKEN`). Put it behind HTTPS (a reverse proxy) if it's reachable from outside.

## Use it

### From an AI agent on the server

Agents that speak MCP use `infinitebuild mcp` (or `infinitebuild mcp --http` from another machine) and
get `ticket_open`, `ticket_look`, `ticket_check`, `ticket_shrink`, `ticket_race`, `ticket_status`,
`ticket_close` and `similar_tickets`. In Claude Code, `/infinitebuild:fix <issue URL>` runs the loop.

### Over REST

```bash
H="Authorization: Bearer $INFINITEBUILD_SERVER_TOKEN"
# open a ticket
curl -s -H "$H" -X POST localhost:8791/api/v1/tickets -d '{"text":"Orders list is empty after login","project":"/app"}'
# before
curl -s -H "$H" -X POST localhost:8791/api/v1/tickets/T1213-ab12/look \
  -d '{"app":"com.acme.pos","steps":"[launch, {tap: Orders}, {assert_text: Order #1042}]"}'
# upload the new build and check it
curl -s -H "$H" --data-binary @app-debug.apk "localhost:8791/api/v1/builds?name=app-debug.apk"
curl -s -H "$H" -X POST localhost:8791/api/v1/tickets/T1213-ab12/check -d '{"apk":"/data/builds/….apk","repeat":3}'
curl -s -H "$H" localhost:8791/api/v1/jobs/J1a2b3c4d          # poll
curl -s -H "$H" localhost:8791/api/v1/tickets/T1213-ab12/pr.md  # PR description
```

Jobs run `INFINITEBUILD_MAX_JOBS` at a time (default 2). Each job leases its own devices, so two
agents never test on the same phone at once; the next job waits for free devices.

### From the command line / any CI

```bash
infinitebuild ticket check T1213-ab12 --apk app-debug.apk --json   # exit 0 on PASS, 1 on FAIL
```

A ticket's folder (`.infinitebuild/tickets/<id>/`) and test (`tests/tickets/<id>.yaml`) live in the app's
repo, so a CI machine can check a ticket opened somewhere else.

### GitHub Actions

```yaml
- uses: achiliesvvi-oss/infinitebuild@v0.6.1
  with:
    apk: app/build/outputs/apk/debug/app-debug.apk
    tests: tests            # or ticket: T1213-ab12
    devices: phone:2
```

It starts Android emulators on the runner, runs the tests (or checks the ticket), writes the result
to the job summary and fails the job on FAIL.

## Autopilot: issues fixed while you sleep

Point a GitHub webhook (event: Issues) at `https://your-server/hooks/github` with a secret, and set:

```bash
INFINITEBUILD_WEBHOOK_SECRET=...           # the same secret
INFINITEBUILD_PROJECT=/srv/your-app        # a git checkout of the app
INFINITEBUILD_LABEL=infinitebuild          # only issues with this label
INFINITEBUILD_AUTOPILOT='claude -p {prompt}'   # optional: the agent to start
```

A new issue with the label opens a ticket, if it was opened by the repository's owner, a member or a
collaborator, or as soon as a maintainer adds the label (strangers can't add labels). With autopilot set, InfiniteBuild also makes a branch
(`infinitebuild/<ticket>`) in its own git worktree and starts the agent there with the ticket and the
loop instructions; the agent's log is in the ticket folder. Configure the agent's own permissions
(which tools it may use, whether it may push or open pull requests) in the agent itself.

## Settings

| Variable | Default | |
|---|---|---|
| `INFINITEBUILD_SERVER_TOKEN` | generated | API token |
| `INFINITEBUILD_MAX_JOBS` | 2 | jobs at once |
| `INFINITEBUILD_LEASE_WAIT` | 900 | seconds a job waits for free devices |
| `INFINITEBUILD_MAX_ATTEMPTS` | 5 | failed checks before a ticket needs a human |
| `INFINITEBUILD_WEBHOOK_SECRET` | — | required for `/hooks/github` |
| `INFINITEBUILD_LABEL` | infinitebuild | issue label that opens a ticket ("" = every issue) |
| `INFINITEBUILD_PROJECT` | — | the app's folder (webhook tickets, autopilot) |
| `INFINITEBUILD_AUTOPILOT` | off | agent command; `{prompt}` and `{ticket}` are filled in |
| `INFINITEBUILD_PROJECTS` | — | extra app folders REST callers may open tickets in (separated by `:`) |
| `INFINITEBUILD_AGENT_ENV` | — | secret environment variables the autopilot agent may keep, e.g. `ANTHROPIC_API_KEY,GH_TOKEN` (all others are removed) |
| `INFINITEBUILD_TRUST_ALL_ISSUES` | off | let new issues from anyone start a ticket (by default: owner, members, collaborators, or once labeled) |
