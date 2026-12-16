"""Updates without Terminal.

Installed copies live in ~/InfiniteBuild/versions/<version>/ and are installed into the app's
Python environment. An update downloads the newest GitHub release next to the old one and
installs it (seconds: the libraries are already there), so going back is just reinstalling
the previous folder. Your emulators, device names, tests and settings are never touched.

People working from a source checkout (git clone) update with `git pull` instead.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__

# The GitHub repository releases come from ("owner/name"). scripts/set_repo.sh fills it in.
REPO = os.environ.get("INFINITEBUILD_REPO", "achiliesvvi-oss/infinitebuild")
API = os.environ.get("INFINITEBUILD_GITHUB_API", "https://api.github.com").rstrip("/")
ROOT = Path(os.environ.get("INFINITEBUILD_INSTALL_ROOT", Path.home() / "InfiniteBuild"))
HOME = Path(os.environ.get("INFINITEBUILD_HOME", Path.home() / ".infinitebuild"))
STATE = HOME / "update.json"
CHECK_EVERY = 24 * 3600


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


# Built in two parts so scripts/set_repo.sh, which replaces the placeholder everywhere, can't rewrite it.
_PLACEHOLDER = "YOUR-" + "GITHUB-USER"


def configured() -> bool:
    """Is there a real GitHub repository to update from (not the placeholder of an unpublished copy)?"""
    return bool(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", REPO)) and not REPO.startswith(_PLACEHOLDER)


def _load() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(d, indent=1))


def install_kind() -> str:
    """'release' (managed by install.sh / `infinitebuild setup`, self-updating), 'homebrew', 'pipx',
    'scoop', 'pip' (package managers update those) or 'source' (a git checkout / dev folder)."""
    from .frontdoor import kind
    return kind()


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _check_url(url: str) -> None:
    """Downloads go over HTTPS only (plain HTTP only to this computer, for tests)."""
    from urllib.parse import urlparse
    u = urlparse(url)
    if u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1")):
        return
    raise RuntimeError(f"refusing a non-HTTPS download: {url[:80]}")


def _get(url: str, timeout: float = 15) -> bytes:
    _check_url(url)
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": f"InfiniteBuild/{__version__}"})
    opener = urllib.request.build_opener(_HttpsOnly)
    try:
        with opener.open(req, timeout=timeout) as r:  # nosec B310 - scheme checked in _check_url
            data = r.read(512 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as e:
        # a private repository answers anonymous requests with "not found": use the signed-in GitHub CLI
        data = _gh_get(url, timeout) if e.code in (401, 403, 404) else None
        if data is None:
            raise
    if len(data) > 512 * 1024 * 1024:
        raise RuntimeError("download is unexpectedly large; refused")
    return data


def _gh_get(url: str, timeout: float) -> bytes | None:
    gh = os.environ.get("INFINITEBUILD_GH", shutil.which("gh") or "")
    if not gh:
        return None
    if url.startswith(API + "/"):
        cmd = [gh, "api", url[len(API) + 1:]]
    else:
        m = re.fullmatch(rf"https://github\.com/{re.escape(REPO)}/releases/download/(v[0-9.]+)/([\w.+-]+)", url)
        if not m:
            return None
        cmd = [gh, "release", "download", m.group(1), "--repo", REPO, "--pattern", m.group(2), "--output", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=max(timeout, 60))
    return r.stdout if r.returncode == 0 else None


def latest_release() -> dict:
    data = json.loads(_get(f"{API}/repos/{REPO}/releases/latest"))
    v = data["tag_name"].lstrip("v")
    assets = {a["name"]: a["browser_download_url"] for a in data.get("assets", [])}
    return {"version": v, "notes": (data.get("body") or "").strip(), "url": data.get("html_url", ""),
            "tarball": assets.get(f"infinitebuild-{v}.tar.gz", ""), "sums": assets.get("SHA256SUMS", "")}


def verify(path: Path, version: str, sums_url: str, log=print) -> str:
    """The download must match the SHA256 the release workflow published. With the GitHub CLI
    installed, the build provenance (who built it, from which commit) is checked too."""
    import hashlib
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    want = os.environ.get("INFINITEBUILD_SHA256", "").strip().lower()  # pin a hash you reviewed
    if not want:
        if not sums_url:
            raise RuntimeError(f"release {version} has no published checksums, so it can't be verified; not installing "
                               "(INFINITEBUILD_ALLOW_UNVERIFIED=1 to install anyway)")
        for line in _get(sums_url, timeout=30).decode().splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].lstrip("*") == f"infinitebuild-{version}.tar.gz":
                want = parts[0].lower()
        if not want:
            raise RuntimeError(f"SHA256SUMS has no entry for infinitebuild-{version}.tar.gz; not installing")
    if digest != want:
        raise RuntimeError(f"checksum mismatch for {version}: got {digest[:16]}…, expected {want[:16]}…; not installing")
    log(f"checksum ok ({digest[:16]}…)")
    gh = os.environ.get("INFINITEBUILD_GH", shutil.which("gh") or "")
    allow_unsigned = os.environ.get("INFINITEBUILD_ALLOW_UNSIGNED") == "1"
    if gh:
        r = subprocess.run([gh, "attestation", "verify", str(path), "--repo", REPO,
                            "--signer-workflow", f"{REPO}/.github/workflows/release.yml"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            log("build provenance ok: built by this repository's release workflow")
            return "verified (checksum + provenance)"
        why = ((r.stderr or r.stdout).strip().splitlines() or ["gh error"])[-1][:200]
        if not allow_unsigned:
            # the checksum comes from the same release, so it can't catch a changed release on its own
            raise RuntimeError(f"build provenance couldn't be verified ({why}); not installing. "
                               "If you trust this release anyway, set INFINITEBUILD_ALLOW_UNSIGNED=1 for one update.")
        log(f"provenance not verified ({why}); installing because INFINITEBUILD_ALLOW_UNSIGNED=1")
    elif os.environ.get("INFINITEBUILD_REQUIRE_PROVENANCE") == "1":
        raise RuntimeError("build provenance needs the GitHub CLI (gh); install it or unset INFINITEBUILD_REQUIRE_PROVENANCE")
    return "verified (checksum)"


def check(force: bool = False) -> dict:
    """Is there a newer version? Cached for a day unless force."""
    st = _load()
    status = {"current": __version__, "kind": install_kind(), "configured": configured(),
              "previous": st.get("previous")}
    from .policy import allowed
    if not allowed("update_check"):
        return {**status, "available": False, "message": "update checks are off by policy"}
    if not configured():
        return {**status, "available": False, "message": "no update source set (scripts/set_repo.sh)"}
    if not force and time.time() - st.get("checked", 0) < CHECK_EVERY and "latest" in st:
        latest = st["latest"]
    else:
        try:
            latest = latest_release()
        except Exception as e:  # noqa: BLE001 - offline, rate-limited, no releases yet
            return {**status, "available": False, "message": f"couldn't check for updates: {e}"}
        st.update(checked=time.time(), latest=latest)
        _save(st)
    avail = _ver(latest["version"]) > _ver(__version__)
    return {**status, "available": avail, "latest": latest["version"], "notes": latest["notes"][:2000],
            "message": f"InfiniteBuild {latest['version']} is available" if avail else "up to date"}


def _pip_install(src: Path, log) -> None:
    extra = os.environ.get("INFINITEBUILD_PIP_EXTRA", "").split()  # tests pass --no-deps
    extras = "windows" if sys.platform == "win32" else "mac"
    cmd = [sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", *extra, f"{src}[{extras}]"]
    log("installing " + src.name)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("install failed: " + (r.stderr or r.stdout)[-800:])


def _fetch(version: str, tarball: str, log, sums: str = "") -> Path:
    dest = ROOT / "versions" / version
    if (dest / "pyproject.toml").exists():
        return dest
    log(f"downloading InfiniteBuild {version}")
    with tempfile.TemporaryDirectory() as tmp:
        tgz = Path(tmp) / "src.tgz"
        tgz.write_bytes(_get(tarball, timeout=120))
        if os.environ.get("INFINITEBUILD_ALLOW_UNVERIFIED") == "1":
            log("⚠️ installing without verifying the download (INFINITEBUILD_ALLOW_UNVERIFIED=1)")
        else:
            verify(tgz, version, sums, log)
        with tarfile.open(tgz) as tf:
            for m in tf.getmembers():  # refuse anything that would land outside the folder
                if m.name.startswith("/") or ".." in Path(m.name).parts or m.issym() or m.islnk():
                    raise RuntimeError(f"unexpected file in release: {m.name}")
            try:
                tf.extractall(tmp, filter="data")  # also refuses device files, absolute paths, setuid bits
            except TypeError:  # Python without extraction filters: members were checked above
                tf.extractall(tmp)  # nosec B202 - every member validated in the loop above
        top = next(p for p in Path(tmp).iterdir() if p.is_dir())
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(top), dest)
    for s in (dest / "scripts").glob("*.sh"):
        s.chmod(0o755)
    return dest


def apply(log=print) -> dict:
    """Install the newest release. Returns {"from", "to"}; restart the app afterwards."""
    from .policy import allowed
    if not allowed("updates"):
        raise RuntimeError("updates are off by policy")
    k = install_kind()
    if k != "release":
        from .frontdoor import UPGRADE
        if k in UPGRADE:
            raise RuntimeError(f"this copy was installed with {k}; update it with `{UPGRADE[k]}`, "
                               "or run `infinitebuild setup` once to get the self-updating app")
        raise RuntimeError("this copy runs from a source folder; update it with `git pull` "
                           "(the app picks the change up on its next start)")
    st = check(force=True)
    if not st.get("available"):
        raise RuntimeError(st["message"])
    latest = _load()["latest"]
    if not latest.get("tarball"):
        raise RuntimeError(f"release {latest['version']} has no verified download yet (it's attached by the release "
                           "workflow a few minutes after publishing); try again shortly")
    src = _fetch(latest["version"], latest["tarball"], log, latest.get("sums", ""))
    _pip_install(src, log)
    cur = ROOT / "versions" / __version__
    d = _load()
    d.update(previous=__version__ if cur.exists() else d.get("previous"), installed=latest["version"],
             updated=time.time())
    _save(d)
    _relink(src)
    _rebuild_app(src, log)
    return {"from": __version__, "to": latest["version"]}


def rollback(log=print) -> dict:
    d = _load()
    prev = d.get("previous")
    src = ROOT / "versions" / (prev or "")
    if not prev or not (src / "pyproject.toml").exists():
        raise RuntimeError("no previous version to go back to")
    _pip_install(src, log)
    d.update(previous=__version__, installed=prev, rolled_back=time.time())
    _save(d)
    _relink(src)
    _rebuild_app(src, log)
    return {"from": __version__, "to": prev}


def _relink(src: Path) -> None:
    """~/InfiniteBuild/current -> the active version (a symlink; a junction on Windows, no admin needed)."""
    cur = ROOT / "current"
    try:
        if sys.platform == "win32":
            if cur.exists() or cur.is_symlink():
                os.rmdir(cur)  # removes the junction, never the version it points at
            subprocess.run(["cmd", "/c", "mklink", "/J", str(cur), str(src)], capture_output=True, check=True)
            return
        if cur.is_symlink() or cur.exists():
            cur.unlink()
        cur.symlink_to(src)
    except (OSError, subprocess.CalledProcessError):
        pass


def _rebuild_app(src: Path, log) -> None:
    """The .app bundle only holds a launcher, but rebuild it so a new icon or name shows up."""
    script = src / "scripts" / "build_mac_app.sh"
    if sys.platform == "darwin" and script.exists():
        subprocess.run(["bash", str(script)], capture_output=True)
    elif sys.platform == "win32":
        from .winapp import make_shortcuts
        make_shortcuts()


def restart_command() -> list[str]:
    if sys.platform == "win32":
        pyw = Path(sys.executable).with_name("pythonw.exe")
        return [str(pyw if pyw.exists() else sys.executable), "-m", "infinitebuild.winapp"]
    return [sys.executable, "-m", "infinitebuild.macapp"]
