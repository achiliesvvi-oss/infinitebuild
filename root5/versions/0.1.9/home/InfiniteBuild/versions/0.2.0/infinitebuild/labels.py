"""Names for devices ("Test warehouse app", "Store tablet - logged in as Orhan").
Shared by the dashboard, the CLI and Claude, stored in ~/.infinitebuild/labels.json."""
from __future__ import annotations

import json
import os
from pathlib import Path

FILE = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild")) / "labels.json"


def all_labels() -> dict[str, str]:
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def get(serial: str) -> str:
    return all_labels().get(serial, "")


def set_label(serial: str, name: str) -> None:
    labels = all_labels()
    name = name.strip()[:80]
    if name:
        labels[serial] = name
    else:
        labels.pop(serial, None)
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(labels, indent=1))


def find(name: str) -> list[str]:
    """Serials whose label matches (exact, case-insensitive)."""
    n = name.strip().lower()
    return [s for s, l in all_labels().items() if l.lower() == n]
