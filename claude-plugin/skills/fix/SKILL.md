---
description: Fix a bug, issue or feature request end to end with InfiniteBuild and prove it on devices. Use when asked to fix a bug, a GitHub issue, a ticket, or to build a feature request.
argument-hint: "[the ticket text or a GitHub issue URL]"
---

Work the InfiniteBuild ticket loop for: $ARGUMENTS

1. `ticket_open` with the text (or `source` = the issue URL). Read its "done when" criteria and any
   similar past tickets: if one was fixed before, start from those files.
2. Find the screen on a device (`snapshot`, `tap_ref`), then `ticket_look(ticket, steps)`. The steps go
   to the screen and ASSERT what should be true. For a bug they must fail now; if they pass, add the
   assertion that shows the bug, or let the condition hunt find where it breaks. Use `ticket_shrink`
   on a long reproduction to find the exact trigger.
3. Change the code.
4. `ticket_check(ticket, build=true)`. Fix everything it lists (still failing, a condition that fails,
   regressions, new crashes or API errors) and check again. For timing or async bugs use repeat=3.
   With two plausible fixes, build both and `ticket_race` them.
5. When it says PASS: show the user the verdict, confidence and report path in a few lines, offer the
   pr.md text as the pull request description, and `ticket_close(ticket, notes)` with one line on the fix.
   If it says the ticket needs a human, stop and explain what's still failing, with the report.
