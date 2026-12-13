"""Test accounts and secrets: logins, PINs and API keys that tests use, kept out of the test files.

    infinitebuild account set manager pin 4321
    infinitebuild account set cashier email cashier@test.platter.app

In a test:  - type: "${account.manager.pin}"   or   - type: "${env.STRIPE_TEST_KEY}"

Values live in ~/.infinitebuild/accounts.json (readable only by you). Claude sees account and
field names, never the values, and reports show ••• instead. Use test accounts only.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
FILE = HOME / "accounts.json"
_REF = re.compile(r"\$\{(account|env)\.([A-Za-z0-9_\-]+)(?:\.([A-Za-z0-9_\-]+))?\}")


def _load() -> dict:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def set_value(account: str, field: str, value: str) -> None:
    d = _load()
    d.setdefault(account, {})[field] = value
    HOME.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(d, indent=1))
    FILE.chmod(0o600)


def remove(account: str, field: str | None = None) -> bool:
    d = _load()
    if account not in d:
        return False
    if field:
        d[account].pop(field, None)
    else:
        del d[account]
    FILE.write_text(json.dumps(d, indent=1))
    return True


def names() -> dict[str, list[str]]:
    """Account -> field names (no values): safe to show Claude."""
    return {a: sorted(f) for a, f in _load().items()}


def secrets() -> list[str]:
    vals = [str(v) for a in _load().values() for v in a.values() if str(v)]
    return sorted(vals, key=len, reverse=True)


def resolve(value):
    """Fill ${account.x.y} / ${env.X} in a step (strings, lists, dicts)."""
    if isinstance(value, str):
        data = None

        def sub(m):
            nonlocal data
            kind, a, f = m.groups()
            if kind == "env":
                if a not in os.environ:
                    raise KeyError(f"environment variable {a} isn't set")
                return os.environ[a]
            data = data if data is not None else _load()
            if a not in data or (f or "") not in data[a]:
                raise KeyError(f"no test account value {a}.{f}; set it with: infinitebuild account set {a} {f} <value>")
            return str(data[a][f])
        return _REF.sub(sub, value)
    if isinstance(value, list):
        return [resolve(v) for v in value]
    if isinstance(value, dict):
        return {k: resolve(v) for k, v in value.items()}
    return value


def mask(text: str | None) -> str | None:
    if not text:
        return text
    for s in secrets():
        if len(s) >= 3:
            text = text.replace(s, "•••")
    return text
