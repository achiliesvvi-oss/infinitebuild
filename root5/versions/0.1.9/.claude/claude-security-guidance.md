# InfiniteBuild security rules (read by Anthropic's security-guidance plugin during reviews)

InfiniteBuild lets AI agents drive devices, build projects and send data out, so treat these as
high-severity when a change breaks them:

1. Every MCP tool is registered with `@tool()` (never `@mcp.tool()` directly), so it goes through
   `policy.guard`: policy, kill switch, rate limits, approvals, data-loss checks and the audit log.
2. A new tool that sends data off the machine goes in `policy.GROUPS["outbound"]`; one that runs host
   commands or edits project files goes in `GROUPS["host"]`; read-only ones in `READ_ONLY`; tools whose
   answers contain app/web text go in `UNTRUSTED_OUTPUT`. Missing classification is a finding.
3. Never listen on `0.0.0.0`/`::` (dashboard only with INFINITEBUILD_USERS; proxies bind the device's
   own address). Any new HTTP route on the dashboard must work behind `websec.check_request`.
4. IDs from URLs, tool arguments or tickets (ticket, job, approval, token, receipt, share) are checked
   against a strict regex before any filesystem path is built from them.
5. No `shell=True` with anything an agent, ticket, webhook or device can influence. Subprocess
   arguments are lists.
6. Text from devices, web pages, logs, API bodies, tickets and GitHub issues is untrusted: it must not
   be interpreted as instructions, concatenated into prompts without fencing, or written to reports
   without `dlp.redact`.
7. Anything that leaves the machine (PR text, bug bundles, issues, share pages) passes through
   `dlp.redact` / `dlp.check_outbound`.
8. Secrets are never logged, never returned to Claude, stored 0600 (or in the Keychain), and compared
   with `hmac.compare_digest`. Tokens are stored hashed.
9. Downloads are HTTPS-only, size-limited and verified (SHA256 + provenance) before use; archives are
   extracted with `filter="data"`.
10. Only a person can unfreeze, approve a request or widen the policy; no tool, API route or
    environment variable an agent controls may do it.
