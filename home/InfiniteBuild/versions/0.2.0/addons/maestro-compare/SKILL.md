---
name: ib-compare
description: Prove a fix or feature for a ticket with before/after Maestro runs on every running emulator and simulator. Use when asked to prove, verify or compare a change against a ticket, or to run flows on many devices at once.
---

Prove the change with `tools/ib_compare.py` (adjust the path if it lives elsewhere).

1. Find the ticket's flow in `.maestro/`. If none covers it, write one that goes to the screen and
   asserts what the ticket says should be true (`assertVisible`, `assertNotVisible`). For a bug, it
   must fail on the old build: that is what proves the fix.
2. Get both builds: the old one (main) and the new one (this branch), as APK/.app files or as the
   install commands this repo uses (e.g. `pnpm dev:run --device {device}`).
3. Run:
   `python tools/ib_compare.py --flows .maestro --before <old> --after <new> --ticket-flows <the flow> --title "<ticket id and title>" --step-shots --json`
   Add `--repeat 3` for timing or async bugs.
4. Read the JSON line:
   - `verdict` PASS and `proven` true: done. Show the user the verdict and offer `ib-compare/pr.md` as
     the PR comment; `ib-compare/report.html` has the screens side by side.
   - `target_failing` > 0: the ticket flow still fails after the change. Open report.html / the failure
     messages in pr.md, fix the code, run again.
   - `regressions` > 0: something that passed before fails now. Fix it; don't touch flows that were
     already failing before (`still_failing`): they aren't caused by this change.
   - `proven` false with a PASS: the ticket flow also passed before, so it doesn't test the ticket.
     Make the assertion specific to the bug, then run again.
5. Report in a few lines: verdict, what was fixed, any regressions, and the report path.
