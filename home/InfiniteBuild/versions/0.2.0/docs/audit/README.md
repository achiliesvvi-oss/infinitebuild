# Security audit of InfiniteBuild 0.7 (December 2026)

`FINAL-REPORT.md` is the unchanged output of a full source audit run with Cloudflare's security-audit skill.
It reviewed commit `4f869b9` (0.7.x, before the hardening release).

**What was done**

- All 14 source units were reviewed by separate read-only reviewers.
- A second, independent check reviewed all 59 findings against the code. It confirmed 52, called 3 primitives (need another bug to be useful), refuted 3, and called 1 not a security issue.

**What was not done**

- The cross-unit pass and the later passes (variant search, history lens, dependency reachability, chain step) did not run.
- The report says so in its header and under "Gaps".
- Bugs that only appear when two units are combined may still be there. A future audit should run those passes.

**Status of the findings**

| Findings | Fixed in |
|---|---|
| Every confirmed finding and primitive in the report, except the one below | 0.8.0–0.8.4 |
| Test-account value visible in `ps` while it is saved to the macOS Keychain (low, F-d99bb6da11) | next release after 0.8.4 |

`scripts/selftest_hardening.py` holds one attack test per finding, and it runs on every commit.

`audit.sarif` holds the same findings in SARIF form for code-scanning tools.

To report a new security problem, see [SECURITY.md](../../SECURITY.md).
