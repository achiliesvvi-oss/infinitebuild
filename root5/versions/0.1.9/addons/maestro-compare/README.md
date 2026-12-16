# ib-compare: before/after proof for a ticket, with your Maestro flows

You already drive devices and prove changes with Maestro. This adds the two things that are missing:

1. **A before/after report for a ticket.** It runs your flows on the old build and the new build and
   tells you what the change fixed, what it broke (passed before, fails now), what was already broken
   (not blamed on the change), what got slower, and shows each screen before and after side by side.
2. **Many devices in parallel.** Every connected emulator and booted simulator runs at the same time,
   either every flow on every device (`matrix`) or flows spread across them (`split`).

It's **one file** (`ib_compare.py`, about 500 lines), Python 3.9+ standard library only. Copy it into
your repo and review it like your own code. It runs only `maestro`, `adb`, `xcrun simctl` and the
install commands you give it, writes only to its output folder, and makes no network calls of its own.
Pillow, if installed, adds "% of the screen changed" to each screenshot pair.

## Use

```bash
# old build vs new build, every flow on every running device
python tools/ib_compare.py --flows .maestro \
  --before builds/main.apk --after builds/pr.apk \
  --ticket-flows .maestro/orders/list.yaml \
  --title "PLAT-123 Orders list empty" --ticket-url https://linear.app/acme/issue/PLAT-123 \
  --step-shots

# your own install step instead of APK files ({device} {platform} {build} are filled in).
# e.g. main checked out in a worktree next to your branch:  git worktree add ../app-main main
python tools/ib_compare.py --flows .maestro/orders \
  --before-cmd "cd ../app-main && pnpm dev:run --device {device}" \
  --after-cmd  "pnpm dev:run --device {device}"
```

Outputs in `ib-compare/`: `report.html` (one file, screenshots inside), `pr.md` (paste as a PR
comment), `junit.xml`, `summary.json`. Exit code 0 = PASS, 1 = FAIL.

**PASS** means no regressions, and every `--ticket-flows` flow passes after the change. It's
**proven** when those flows also failed before it (so they really test the ticket).

| Option | |
|---|---|
| `--devices a,b` | which devices (default: every adb device + booted iOS simulator) |
| `--mode split` | spread flows across devices instead of running every flow on every device |
| `--step-shots` | screenshot after every step (uses a hidden temporary copy of each flow, removed afterwards) |
| `--repeat 3` | run the ticket flows 3 times after the change; any failure counts (flake guard) |
| `--env KEY=VALUE` | passed to `maestro -e` |
| `--skip-before` | only run the new build |
| `--json` | one-line JSON summary on stdout, for agents and scripts |

## With Claude Code

Copy `SKILL.md` to `.claude/skills/ib-compare/SKILL.md` in your repo. Then "prove the fix for
PLAT-123 on all emulators" makes Claude write or pick the ticket's Maestro flow, run ib-compare and
report the verdict, using your normal Claude Code permissions (it's a shell command, so Claude Code
asks before running it unless you allow it).

## In CI

```yaml
- run: python tools/ib_compare.py --flows .maestro --before main.apk --after app-debug.apk --ticket-flows .maestro/orders/list.yaml
- if: always()
  uses: actions/upload-artifact@v4
  with: {name: before-after, path: ib-compare}
```

## Tests

`python tests/test_ib_compare.py` runs it against a fake `maestro` and `adb` (no devices needed).
