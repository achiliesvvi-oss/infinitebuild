---
description: Run tests on InfiniteBuild devices from a short sentence, e.g. /infinitebuild:test checkout on the tablet
disable-model-invocation: true
argument-hint: "[which tests] [on which devices]"
---

Call the InfiniteBuild `test` tool for: $ARGUMENTS

Split the request into `what` (which tests: empty for all, a path, a tag or part of a test name) and
`on` (which devices: emulator, phone, tablet, POS, kitchen display, iPhone, iPad, browser, a device
name, or empty for all). Then summarize the result in a few lines with the report path. If something
failed, explain the cause from the diagnosis and offer to fix it.
