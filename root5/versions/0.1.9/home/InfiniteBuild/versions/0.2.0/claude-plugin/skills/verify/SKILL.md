---
description: Update the app on every InfiniteBuild device, run its tests in parallel and diagnose failures.
disable-model-invocation: true
argument-hint: "[project folder]"
---

Call the InfiniteBuild `verify` tool with project_dir set to $ARGUMENTS, or to the current project
folder if none was given. If it fails, call `diagnose` on the failing device, fix the cause in the
code, and call `verify` again. Stop when everything passes or when the fix needs a decision from
the user, and summarize in a few lines.
