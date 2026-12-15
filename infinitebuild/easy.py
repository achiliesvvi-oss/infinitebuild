"""Plain-English commands: "run my tests on the tablet", "test checkout on the iPhone",
"run these tests on my emulator".

  * Devices by everyday words: emulator, phone, tablet, POS / till, kitchen display, iPhone, iPad,
    browser, foldable, or a name you gave a device. When none of that kind is running, `test`
    starts one.
  * Tests by everyday words: "all", a folder or file, a tag ("payments"), or part of a test's name
    ("checkout"). Tests are found in the project's tests/, e2e/ or .infinitebuild/tests/ folder.
"""
from __future__ import annotations

import asyncio
import difflib
import re
from pathlib import Path

FILLER = {"my", "the", "on", "a", "an", "of", "both", "these", "this", "that", "those", "please", "and",
          "to", "in", "using", "with", "for", "it", "them", "one", "ones", "running"}

# word -> (kind, profile prefixes or None, what to start when none is running)
WORDS = {
    "emulator": ("android", None, "phone:1"), "emulators": ("android", None, "phone:1"),
    "android": ("android", None, "phone:1"), "androids": ("android", None, "phone:1"),
    "phone": ("android", ("phone",), "phone:1"), "phones": ("android", ("phone",), "phone:1"),
    "mobile": ("android", ("phone",), "phone:1"), "mobiles": ("android", ("phone",), "phone:1"),
    "tablet": ("android", ("tablet",), "tablet:1"), "tablets": ("android", ("tablet",), "tablet:1"),
    "pos": ("android", ("pos", "sunmi"), "pos:1"), "till": ("android", ("pos", "sunmi"), "pos:1"),
    "tills": ("android", ("pos", "sunmi"), "pos:1"), "counter": ("android", ("pos", "sunmi"), "pos:1"),
    "sunmi": ("android", ("sunmi",), "sunmi-t2s:1"),
    "kds": ("android", ("kds",), "kds:1"), "kitchen": ("android", ("kds",), "kds:1"),
    "foldable": ("android", ("fold",), "fold-closed:1"), "fold": ("android", ("fold",), "fold-closed:1"),
    "iphone": ("ios", ("ios-iphone",), "ios-iphone:1"), "iphones": ("ios", ("ios-iphone",), "ios-iphone:1"),
    "ios": ("ios", None, "ios-iphone:1"), "simulator": ("ios", None, "ios-iphone:1"),
    "simulators": ("ios", None, "ios-iphone:1"), "ipad": ("ios", ("ios-ipad",), "ios-ipad:1"),
    "ipads": ("ios", ("ios-ipad",), "ios-ipad:1"),
    "web": ("web", None, "web-desktop:1"), "browser": ("web", None, "web-desktop:1"),
    "browsers": ("web", None, "web-desktop:1"), "chrome": ("web", None, "web-desktop:1"),
}
REAL_WORDS = {"real", "physical", "usb", "handheld", "hardware"}
ALL_WORDS = {"all", "every", "everything", "device", "devices", "everywhere", "fleet"}
EXTRA = {"display", "screen", "screens", "pro", "max", "mini", "landscape"}  # glue in "kitchen display"


class NoneRunning(Exception):
    def __init__(self, phrase: str, start: str):
        super().__init__(f"no {phrase} is running")
        self.phrase, self.start = phrase, start


def words_of(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9\-]+", text.lower()) if w not in FILLER]


def understands(text: str) -> bool:
    ws = words_of(text)
    return bool(ws) and all(w in WORDS or w in ALL_WORDS or w in EXTRA or w in REAL_WORDS or w.isdigit() for w in ws)


async def match(serials: list[str], text: str) -> list[str]:
    """Pick devices by everyday words. Raises NoneRunning (with what to start) if none match."""
    from .dashboard import _profile_for
    ws = words_of(text)
    count = next((int(w) for w in ws if w.isdigit()), None)
    kinds = [WORDS[w] for w in ws if w in WORDS]
    from .device import Device
    from .realdev import maybe_real, real_serials
    real = await real_serials([Device(s) for s in serials if maybe_real(s)])
    if any(w in REAL_WORDS for w in ws):
        serials = [s for s in serials if s in real]
        if not serials:
            raise NoneRunning("real device", None)
        if not kinds:
            return serials[:count] if count else serials
        # "my real phone" / "the real tablet": tell them apart by shape (tablets are squarer)
        want_tablet = any(k[1] and "tablet" in k[1] for k in kinds)
        want_phone = any(k[1] and "phone" in k[1] for k in kinds)
        if want_tablet or want_phone:
            from .fleet import devices as _d
            shaped = []
            for dev in await _d(",".join(serials), respect_claims=False, include_real=True):
                try:
                    w, h = await dev.size()
                    tablet = max(w, h) / max(1, min(w, h)) < 1.5
                except Exception:  # noqa: BLE001
                    tablet = False
                if tablet == want_tablet:
                    shaped.append(dev.serial)
            serials = shaped or serials
        return serials[:count] if count else serials
    else:
        serials = [s for s in serials if s not in real]  # real phones only when asked for
    if not kinds:
        chosen = list(serials)
    else:
        async def info(s):
            kind = "web" if s.startswith("web-") else "ios" if s.startswith("ios-") else "android"
            prof = kind
            try:
                from .fleet import devices as _d
                dev = (await _d(s, respect_claims=False))[0]
                w, h = await dev.size()
                prof = _profile_for(kind, w, h, getattr(dev, "name", "")) or kind
            except Exception:  # noqa: BLE001
                pass
            return s, kind, prof
        infos = await asyncio.gather(*(info(s) for s in serials))
        chosen = []
        for s, kind, prof in infos:
            for k, prefixes, _ in kinds:
                if kind == k and (prefixes is None or any(prof.startswith(p) for p in prefixes)):
                    chosen.append(s)
                    break
        if not chosen:
            phrase = " ".join(w for w in ws if w in WORDS or w in EXTRA)
            raise NoneRunning(phrase, kinds[0][2])
    return chosen[:count] if count else chosen


# ---------------------------------------------------------------------- tests ---
TEST_DIRS = ("tests", "e2e", ".infinitebuild/tests", "test/e2e", "infinitebuild-tests")


def tests_folder(root: Path) -> Path | None:
    for d in TEST_DIRS:
        p = root / d
        if p.is_dir() and any(p.glob("**/*.y*ml")):
            return p
    return None


def find_tests(what: str, root: Path) -> tuple[list[Path], str, str | None]:
    """-> (test files, how they were picked, tags to filter by or None)"""
    from .agent import test_files
    from .testrunner import load
    what = (what or "").strip()
    p = Path(what).expanduser()
    if what and not p.is_absolute():
        p = root / p
    if what and (p.exists() or any(ch in what for ch in "*?")):
        from .policy import load, _inside
        roots = [Path(root)] + list(load()["projects"] or [])
        if ".." in Path(what).parts or (p.exists() and not any(_inside(p, r) for r in roots)):
            raise PermissionError(f"{what} is outside the project ({root})")
    if what and p.exists():
        return test_files(p), f"from {what}", None
    if what and any(ch in what for ch in "*?"):
        files = sorted(Path(root).glob(what))
        if files:
            return files, f"matching {what}", None
    folder = tests_folder(root)
    if not folder:
        return [], "no tests folder found (tests/, e2e/ or .infinitebuild/tests/)", None
    files = test_files(folder)
    ws = [w for w in words_of(what) if w not in {"test", "tests", "run", "all", "every", "suite", "saved"}]
    if not ws:
        return files, f"all {len(files)} tests in {folder.relative_to(root) if folder.is_relative_to(root) else folder}", None
    specs = {}
    for f in files:
        try:
            specs[f] = load(f)
        except Exception:  # noqa: BLE001
            pass
    tags = {str(t).lower() for s in specs.values() for t in s.get("tags", [])}
    hit_tags = [w for w in ws if w in tags]
    if hit_tags:
        picked = [f for f, s in specs.items() if set(hit_tags) & {str(t).lower() for t in s.get("tags", [])}]
        return picked, f"tagged {', '.join(hit_tags)}", ",".join(hit_tags)
    def score(f: Path) -> float:
        name = (specs.get(f, {}).get("name") or f.stem).lower() + " " + f.stem.lower().replace("_", " ")
        best = 0.0
        for w in ws:
            if w in name:
                best += 1.0
            else:
                best += max((difflib.SequenceMatcher(None, w, part).ratio() for part in name.split()), default=0) * 0.8
        return best / len(ws)
    ranked = sorted(((score(f), f) for f in specs), reverse=True)
    picked = [f for s, f in ranked if s >= 0.75]
    if picked:
        return picked, f"matching \"{' '.join(ws)}\"", None
    return [], f"no saved test matches \"{' '.join(ws)}\"", None


def project_root(project: str = "") -> Path:
    """The app being worked on: what Claude passed, else the folder Claude Code was opened in, else here.
    A placeholder that wasn't filled in (no project open) is ignored."""
    import os
    env = os.environ.get("INFINITEBUILD_PROJECT", "")
    if "${" in env:
        env = ""
    return Path(project or env or Path.cwd()).expanduser().resolve()


def is_app_project(root: Path) -> bool:
    return any((root / f).exists() for f in ("package.json", "app.json", "android/app/build.gradle",
                                              "android/app/build.gradle.kts", "app/build.gradle", "app/build.gradle.kts"))
