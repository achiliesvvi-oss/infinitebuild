"""InfiniteBuild: run Android emulators (phones, tablets, Sunmi POS), iOS simulators and web
browsers at once, and let Claude see, control and test all of them."""
import os as _os
from pathlib import Path as _Path

__version__ = "0.8.0"


def _migrate_from_droidfleet() -> None:
    """InfiniteBuild used to be called DroidFleet: carry over settings, device names, receipts."""
    if _os.environ.get("INFINITEBUILD_HOME"):
        return
    old, new = _Path.home() / ".droidfleet", _Path.home() / ".infinitebuild"
    try:
        if old.is_dir() and not new.exists():
            old.rename(new)
    except OSError:
        pass


_migrate_from_droidfleet()
