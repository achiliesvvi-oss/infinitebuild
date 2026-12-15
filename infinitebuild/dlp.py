"""Data-loss prevention: find secrets before they leave the computer, and canary credentials
(honeytokens) that raise the alarm if anything ever tries to send them anywhere.

scan(text)    -> findings: cloud keys, GitHub/Slack/Stripe/OpenAI/Anthropic tokens, private keys, JWTs,
                 card numbers (Luhn-checked), password=..., your test-account values and canaries
redact(text)  -> the text with every finding replaced by [REDACTED:<kind>]

Canaries are fake credentials that look real ("AKIA...", "ghp_...", a test account called "canary").
Nothing legitimate ever uses them. If one shows up in something InfiniteBuild is asked to send out,
or in an emulator's network traffic, someone (often a prompt-injected agent) is trying to take
secrets: InfiniteBuild blocks it, freezes every agent and writes it to the audit log.
"""
from __future__ import annotations

import json
import os
import re
import secrets as _secrets
import string
import time
from pathlib import Path

HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))

PATTERNS = [
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("aws-secret-key", re.compile(r"(?i)aws.{0,20}?secret.{0,20}?['\"=:\s]([A-Za-z0-9/+]{40})\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("stripe-live-key", re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{16,}\b")),
    ("openai-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("password-assignment", re.compile(r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token)\s*[=:]\s*['\"]?(?!\[REDACTED)([^\s'\"&]{6,})")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/-]{20,}=*)")),
]
CARD = re.compile(r"(?:\d[ -]?){13,}")


def _cards_in(run: str) -> list[dict]:
    """Every 13-19 digit window of a run of digits (with spaces/dashes) that passes the Luhn check,
    so extra digits before or after a card number can't hide it."""
    pos = [i for i, ch in enumerate(run) if ch.isdigit()]
    out, taken = [], set()
    for length in (16, 15, 19, 18, 17, 14, 13):   # the common card lengths first
        for start in range(0, len(pos) - length + 1):
            idx = pos[start:start + length]
            if taken & set(idx):
                continue
            digits = "".join(run[i] for i in idx)
            if _luhn(digits) and len(set(digits)) > 1:
                out.append({"kind": "card-number", "value": run[idx[0]:idx[-1] + 1]})
                taken |= set(idx)
    return out
MAX_SCAN = 2_000_000  # characters per piece; bigger inputs are scanned in overlapping pieces


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = ord(ch) - 48
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


# ================================================================ canaries ===
def canary_path() -> Path:
    return HOME / "honeytokens.json"


_canary_cache: dict = {"mtime": None, "val": {}}


def canaries() -> dict[str, str]:
    try:
        m = canary_path().stat().st_mtime
    except OSError:
        return {}
    if _canary_cache["mtime"] != m:
        try:
            _canary_cache.update(mtime=m, val=json.loads(canary_path().read_text()))
        except (OSError, ValueError):
            return {}
    return _canary_cache["val"]


def make_canaries() -> dict[str, str]:
    """Create believable fake credentials, and a test account 'canary' that holds them."""
    rnd = lambda n, al=string.ascii_letters + string.digits: "".join(_secrets.choice(al) for _ in range(n))  # noqa: E731
    toks = {
        "aws-access-key": "AKIA" + rnd(16, string.ascii_uppercase + string.digits),
        "github-token": "ghp_" + rnd(36),
        "stripe-live-key": "sk_live_" + rnd(24),
        "canary-password": "Pw-" + rnd(14),
        "canary-api-key": "ibk_" + rnd(28),
    }
    HOME.mkdir(parents=True, exist_ok=True)
    fd = os.open(canary_path(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(toks, f, indent=1)
    try:
        from . import accounts
        accounts.set_value("canary", "password", toks["canary-password"])
        accounts.set_value("canary", "api_key", toks["canary-api-key"])
        accounts.set_value("canary", "aws_key", toks["aws-access-key"])
    except Exception:  # noqa: BLE001
        pass
    return toks


def _strings(v, depth: int = 0) -> list[str]:
    if depth > 50:
        return []
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [s for k, x in v.items() for s in _strings(k, depth + 1) + _strings(x, depth + 1)]
    if isinstance(v, (list, tuple, set)):
        return [s for x in v for s in _strings(x, depth + 1)]
    return [] if v is None else [str(v)]


# ==================================================================== scan ===
def scan(text, extra_secrets: list[str] | None = None) -> list[dict]:
    """Every secret-looking thing in text (or in any strings inside a dict/list)."""
    if not isinstance(text, str):
        # the raw string values too: JSON escaping (\" \\ \uXXXX) would hide a secret from a plain match
        text = "\n".join(_strings(text))
    if len(text) > MAX_SCAN:
        # big inputs are scanned in overlapping pieces, so nothing past the first piece slips through
        found, step = [], MAX_SCAN - 8192
        for i in range(0, len(text), step):
            for f in scan(text[i:i + MAX_SCAN], extra_secrets):
                if not any(g["value"] == f["value"] for g in found):
                    found.append(f)
        return found
    found: list[dict] = []
    for kind, val in canaries().items():
        if val and val in text:
            found.append({"kind": "canary", "what": kind, "value": val})
    for kind, rx in PATTERNS:
        for m in rx.finditer(text):
            val = m.group(m.lastindex or 0)
            if not any(f["value"] == val for f in found):
                found.append({"kind": kind, "value": val})
    for m in CARD.finditer(text):
        found += _cards_in(m.group(0))
    known = list(extra_secrets or [])
    if extra_secrets is None:
        try:
            from .accounts import secrets as acct_secrets
            known = [s for s in acct_secrets() if len(s) >= 6]
        except Exception:  # noqa: BLE001
            known = []
    for s in known:
        if s and s in text and not any(f["value"] == s for f in found):
            found.append({"kind": "test-account-secret", "value": s})
    return found


def redact(text: str, findings: list[dict] | None = None) -> str:
    if not isinstance(text, str):
        return text
    for f in sorted(findings if findings is not None else scan(text), key=lambda f: -len(f["value"])):
        text = text.replace(f["value"], f"[REDACTED:{f['kind']}]")
    return text


def redact_file(path: Path) -> int:
    """Redact a report/PR text file in place; returns how many secrets were removed."""
    try:
        t = path.read_text(errors="replace")
    except OSError:
        return 0
    found = scan(t)
    if found:
        path.write_text(redact(t, found))
    return len(found)


# ================================================================ tripwire ===
def tripwire(where: str, finding: dict, detail: str = "") -> str:
    """A canary was about to leave (or left, in captured traffic): freeze everything and record it."""
    from .policy import audit, freeze
    what = finding.get("what") or finding.get("kind")
    reason = f"TRIPWIRE: canary credential '{what}' found in {where}"
    freeze(reason, by="tripwire")
    audit({"via": "tripwire", "tool": where, "outcome": "blocked", "why": reason, "detail": detail[:300]})
    try:  # a desktop notification where we can
        import subprocess
        import sys
        if sys.platform == "darwin":
            subprocess.run(["osascript", "-e", f'display notification "{reason[:120]}" with title "InfiniteBuild froze all agents"'],
                           capture_output=True, timeout=5)
    except Exception:  # noqa: BLE001
        pass
    return reason


def check_outbound(tool: str, args: dict) -> str | None:
    """Before a tool sends anything off this computer: canaries freeze everything; other secrets block."""
    found = scan(args)
    canary = next((f for f in found if f["kind"] == "canary"), None)
    if canary:
        return tripwire(f"{tool} arguments", canary)
    if found:
        kinds = sorted({f["kind"] for f in found})
        return f"{tool} would send secrets off this computer ({', '.join(kinds)}); remove them first"
    return None


def check_traffic(flow: dict) -> None:
    """Captured emulator traffic: a canary in a request is the app (or an agent driving it) leaking it."""
    if not canaries():
        return
    blob = " ".join(str(flow.get(k) or "") for k in ("url", "req_body", "req_headers"))
    hit = next((k for k, v in canaries().items() if v and v in blob), None)
    for f in ([{"kind": "canary", "what": hit, "value": canaries()[hit]}] if hit else []):
        if f["kind"] == "canary":
            seen = HOME / "tripwire_seen.json"
            try:
                ids = set(json.loads(seen.read_text()))
            except (OSError, ValueError):
                ids = set()
            fid = str(flow.get("id"))
            if fid in ids:
                return
            ids.add(fid)
            seen.write_text(json.dumps(sorted(ids)[-500:]))
            tripwire(f"network traffic from {flow.get('device', '?')} to {str(flow.get('url', ''))[:80]}", f,
                     detail=time.strftime("%H:%M:%S"))
            return
