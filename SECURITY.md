# Security Policy

InfiniteBuild controls devices, captures network traffic and can install apps, so security reports matter to us.

## Reporting a vulnerability

**Please don't open a public issue.** Instead, use GitHub's private vulnerability reporting ("Security" tab, then "Report a vulnerability"). Only the maintainers see it.

Include what you found, how to reproduce it, and the impact. We'll reply within 5 working days.

## Things to know when running InfiniteBuild

- The dashboard listens on **localhost only** unless `INFINITEBUILD_USERS` is set. If you expose it, put HTTPS in front of it, because it can control every device and read captured API traffic.
- API capture decrypts HTTPS from the devices and stores request and response bodies in `~/.infinitebuild/network/flows.jsonl`. Use test accounts only, and clear it with `api_clear`.
- The mitmproxy certificate in `~/.mitmproxy/` can read traffic it's trusted for. Never install it on a personal phone.
- Images with Google services built by `build-image --gapps` are for internal testing only.
