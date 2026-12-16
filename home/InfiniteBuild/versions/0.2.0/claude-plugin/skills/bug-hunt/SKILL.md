---
description: Hunt for crashes in an app across every InfiniteBuild device and report unique ones with source lines.
disable-model-invocation: true
argument-hint: "<app id> [minutes]"
---

Call the InfiniteBuild `bug_hunt` tool for $ARGUMENTS (app id first, then minutes, default 10),
passing the current project folder as project_dir. Then list each unique crash with its source
line and how to reproduce it, most frequent first, and offer to fix the top one.
