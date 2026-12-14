"""Test accounts and secrets: logins, PINs and API keys that tests use, kept out of the test files.

    infinitebuild account set manager pin 4321
    infinitebuild account set cashier email cashier@test.platter.app

In a test:  - type: "${account.manager.pin}"   or   - type: "${env.STRIPE_TEST_KEY}"

On macOS the values are kept in your login Keychain (service "InfiniteBuild"); elsewhere in
~/.infinitebuild/accounts.json, readable only by you. accounts.json then holds only the names.
Claude sees account and field names, never the values, and reports show ••• instead.
Use test accounts only.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
FILE = HOME / "accounts.json"
_REF = re.compile(r"\$\{(account|env)\.([A-Za-z0-9_\-]+)(?:\.([A-Za-z0-9_\-]+))?\}")


KEYCHAIN_MARK = {"in": "keychain"}


def _security() -> str | None:
    """macOS `security` (Keychain); INFINITEBUILD_SECURITY_BIN overrides it (tests), "" turns it off."""
    import shutil
    import sys
    b = os.environ.get("INFINITEBUILD_SECURITY_BIN")
    if b is not None:
        return b or None
    return shutil.which("security") if sys.platform == "darwin" else None


def _kc_get(account: str, field: str) -> str | None:
    import subprocess
    r = subprocess.run([_security(), "find-generic-password", "-s", "InfiniteBuild", "-a", f"{account}.{field}", "-w"],
                       capture_output=True, text=True)
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def _kc_set(account: str, field: str, value: str) -> bool:
    import subprocess
    # the value goes through stdin-less argv only to the local `security` tool; -U updates in place
    r = subprocess.run([_security(), "add-generic-password", "-U", "-s", "InfiniteBuild", "-a", f"{account}.{field}",
                        "-w", value], capture_output=True, text=True)
    return r.returncode == 0


def _kc_del(account: str, field: str) -> None:
    import subprocess
    subprocess.run([_security(), "delete-generic-password", "-s", "InfiniteBuild", "-a", f"{account}.{field}"],
                   capture_output=True, text=True)


def _raw() -> dict:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def _write(d: dict) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(d, indent=1))
    tmp.replace(FILE)
    try:
        FILE.chmod(0o600)
    except OSError:
        pass


def _load() -> dict:
    d = _raw()
    if not any(v == KEYCHAIN_MARK for a in d.values() for v in a.values()):
        return d
    out: dict = {}
    for a, fields in d.items():
        out[a] = {}
        for f, v in fields.items():
            if v == KEYCHAIN_MARK and _security():
                got = _kc_get(a, f)
                if got is not None:
                    out[a][f] = got
            elif v != KEYCHAIN_MARK:
                out[a][f] = v
    return out


def set_value(account: str, field: str, value: str) -> None:
    d = _raw()
    if _security() and _kc_set(account, field, value):
        d.setdefault(account, {})[field] = KEYCHAIN_MARK
    else:
        d.setdefault(account, {})[field] = value
    _write(d)


def remove(account: str, field: str | None = None) -> bool:
    d = _raw()
    if account not in d:
        return False
    for f in ([field] if field else list(d[account])):
        if d[account].get(f) == KEYCHAIN_MARK and _security():
            _kc_del(account, f)
        d[account].pop(f, None)
    if not field or not d[account]:
        d.pop(account, None)
    _write(d)
    return True


def migrate_to_keychain() -> int:
    """Move plain values already in accounts.json into the Keychain (macOS)."""
    if not _security():
        return 0
    d, n = _raw(), 0
    for a, fields in d.items():
        for f, v in list(fields.items()):
            if v != KEYCHAIN_MARK and _kc_set(a, f, str(v)):
                fields[f] = KEYCHAIN_MARK
                n += 1
    if n:
        _write(d)
    return n


def names() -> dict[str, list[str]]:
    """Account -> field names (no values): safe to show Claude."""
    return {a: sorted(f) for a, f in _raw().items()}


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
