"""Installer, in-app updates, rollback and the Claude Code connection, against a fake GitHub
and a fake `claude` command. Run from an empty folder: python /path/to/scripts/selftest_release.py"""
import http.server, io, json, os, shutil, subprocess, sys, tarfile, threading, time, venv
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[1]
W = Path.cwd().resolve()
if W == REPO_DIR or REPO_DIR in W.parents:  # this suite writes fake homes and venvs into W
    import tempfile
    W = Path(tempfile.mkdtemp(prefix="ib-release-test-")).resolve()
n = 0
def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c: sys.exit(1)
    n += 1

# ---- release tarballs, like GitHub's (one top folder)
def make_tar(version: str, evil: bool = False) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for p in REPO_DIR.rglob("*"):
            rel = p.relative_to(REPO_DIR)
            if any(part in ("__pycache__", ".git", "runs", "hunts", "build", "dist") or part.endswith(".egg-info") for part in rel.parts):
                continue
            if p.is_file():
                data = p.read_bytes()
                if rel.as_posix() == "infinitebuild/__init__.py":
                    import re as _r
                    data = _r.sub(rb'__version__ = "[^"]+"', f'__version__ = "{version}"'.encode(), data)
                if rel.as_posix() == "scripts/start_mac.sh":   # the real one installs the Android SDK
                    data = b'#!/bin/bash\necho "start_mac ran with $* release=$INFINITEBUILD_RELEASE_INSTALL" > "$HOME/start_mac.log"\n'
                ti = tarfile.TarInfo(f"me-infinitebuild-abc123/{rel.as_posix()}"); ti.size = len(data); ti.mode = 0o644
                tf.addfile(ti, io.BytesIO(data))
        if evil:
            ti = tarfile.TarInfo("me-infinitebuild-abc123/../../escape.txt"); ti.size = 3
            tf.addfile(ti, io.BytesIO(b"bad"))
    return buf.getvalue()

LATEST = {"v": "0.3.0", "evil": False, "badsum": False, "noassets": False}
TARS = {}
class GH(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        base = f"http://127.0.0.1:{self.server.server_port}"
        if self.path == "/repos/me/infinitebuild/releases/latest" or self.path.startswith("/repos/me/infinitebuild/releases/tags/v"):
            v = self.path.rsplit("/v", 1)[1] if "/tags/" in self.path else LATEST["v"]
            assets = [] if LATEST["noassets"] else [
                {"name": f"infinitebuild-{v}.tar.gz", "browser_download_url": f"{base}/dl/v{v}/infinitebuild-{v}.tar.gz"},
                {"name": "SHA256SUMS", "browser_download_url": f"{base}/dl/v{v}/SHA256SUMS"}]
            body = json.dumps({"tag_name": f"v{v}", "body": "Faster boot\nNew KDS profile",
                               "tarball_url": f"{base}/repos/me/infinitebuild/tarball/v{v}",
                               "html_url": f"{base}/r/v{v}", "assets": assets}).encode()
        elif self.path.startswith("/dl/v") and self.path.endswith(".tar.gz"):
            v = self.path.split("/")[2][1:]
            key = (v, LATEST["evil"])
            TARS.setdefault(key, make_tar(v, LATEST["evil"]))
            body = TARS[key]
        elif self.path.startswith("/dl/v") and self.path.endswith("SHA256SUMS"):
            import hashlib
            v = self.path.split("/")[2][1:]
            key = (v, LATEST["evil"])
            TARS.setdefault(key, make_tar(v, LATEST["evil"]))
            h = "0" * 64 if LATEST["badsum"] else hashlib.sha256(TARS[key]).hexdigest()
            body = f"{h}  infinitebuild-{v}.tar.gz\n".encode()
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.end_headers(); self.wfile.write(body)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GH)
threading.Thread(target=srv.serve_forever, daemon=True).start()
API = f"http://127.0.0.1:{srv.server_port}"

HOME = W / "home"; HOME.mkdir()
ROOT = HOME / "InfiniteBuild"
VENV = HOME / ".infinitebuild-venv"
venv.EnvBuilder(system_site_packages=True, with_pip=True).create(VENV)
PY = str(VENV / "bin" / "python")
ENV = {**os.environ, "HOME": str(HOME), "INFINITEBUILD_REPO": "me/infinitebuild", "INFINITEBUILD_GITHUB_API": API,
       "INFINITEBUILD_HOME": str(HOME / ".infinitebuild"), "INFINITEBUILD_PIP_EXTRA": "--no-deps",
       "INFINITEBUILD_OS": "Darwin", "INFINITEBUILD_VENV": str(VENV), "PYTHONNOUSERSITE": "1",
       "INFINITEBUILD_GH": ""}
for k in ("no_proxy", "NO_PROXY"):
    ENV.pop(k, None)

def sh(cmd, env=None, **kw):
    return subprocess.run(cmd, env=env or ENV, capture_output=True, text=True, cwd=W, **kw)
def installed_version():
    return sh([PY, "-c", "import infinitebuild;print(infinitebuild.__version__)"]).stdout.strip()

# 1) the one-line installer, against the fake GitHub (pretending to be a Mac)
LATEST["v"] = "0.2.0"
answers = W / "answers"; answers.write_text("n\n")
r = sh(["bash", str(REPO_DIR / "install.sh")], env={**ENV, "INFINITEBUILD_TTY": str(answers)})
check(r.returncode == 0 and (ROOT / "versions/0.2.0/pyproject.toml").exists(), "install.sh downloaded the latest release")
check((ROOT / "current").resolve() == (ROOT / "versions/0.2.0").resolve(), "~/InfiniteBuild/current points at it")
check("release=1" in (HOME / "start_mac.log").read_text(), "install.sh ran the setup in release mode")
r = sh(["bash", str(REPO_DIR / "install.sh")], env={**ENV, "INFINITEBUILD_TTY": str(answers)})
check(r.returncode == 0 and "downloading" not in r.stdout, "running it again skips the download")
check("checksum" in sh(["bash", str(REPO_DIR / "install.sh")], env={**ENV, "INFINITEBUILD_TTY": str(answers),
      "INFINITEBUILD_INSTALL_ROOT": str(W / "root2")}).stdout, "install.sh checks the download's SHA256")
LATEST["badsum"] = True
r = sh(["bash", str(REPO_DIR / "install.sh")], env={**ENV, "INFINITEBUILD_TTY": str(answers), "INFINITEBUILD_INSTALL_ROOT": str(W / "root3")})
check(r.returncode != 0 and "checksum mismatch" in r.stdout and not (W / "root3/versions/0.2.0").exists(),
      "install.sh refuses a download that doesn't match its checksum")
LATEST.update(badsum=False, noassets=True)
r = sh(["bash", str(REPO_DIR / "install.sh")], env={**ENV, "INFINITEBUILD_TTY": str(answers), "INFINITEBUILD_INSTALL_ROOT": str(W / "root4")})
check(r.returncode != 0 and "no verified download" in r.stdout, "install.sh refuses a release with no verified download")
LATEST["noassets"] = False
r = sh(["bash", str(REPO_DIR / "install.sh")], env={**ENV, "INFINITEBUILD_TTY": str(answers),
       "INFINITEBUILD_INSTALL_ROOT": str(W / "root5"), "INFINITEBUILD_VERSION": "0.1.9"})
check(r.returncode == 0 and (W / "root5/versions/0.1.9/pyproject.toml").exists(), "install.sh can pin a version")
r = sh(["bash", str(REPO_DIR / "install.sh")], env={**ENV, "INFINITEBUILD_OS": "Windows_NT"})
check(r.returncode != 0, "refuses unsupported systems")

# install 0.2.0 the way start_mac.sh does for releases (not editable)
r = sh([PY, "-m", "pip", "install", "-q", "--no-deps", str(ROOT / "versions/0.2.0")])
check(r.returncode == 0 and installed_version() == "0.2.0", f"release 0.2.0 installed into the app's Python {r.stderr[-600:]} {installed_version()}")

# 2) update check
LATEST["v"] = "0.3.0"
r = sh([PY, "-m", "infinitebuild", "self-update", "--check"])
check("0.3.0 is available" in r.stdout and "New KDS profile" in r.stdout, "self-update --check sees 0.3.0 with notes")
st = json.loads(sh([PY, "-c", "import json,infinitebuild.updater as u;print(json.dumps(u.check()))"]).stdout)
check(st["available"] and st["kind"] == "release", "release install can update itself")

# 3) update
r = sh([PY, "-m", "infinitebuild", "self-update"])
check(r.returncode == 0 and "0.2.0 → 0.3.0" in r.stdout, f"updated: {r.stdout.strip() or r.stderr[-300:]}")
check(installed_version() == "0.3.0" and (ROOT / "current").resolve().name == "0.3.0", "now running 0.3.0")
r = sh([PY, "-m", "infinitebuild", "self-update", "--check"])
check("up to date" in r.stdout, "then it's up to date")

# 4) rollback
r = sh([PY, "-m", "infinitebuild", "self-update", "--rollback"])
check(r.returncode == 0 and installed_version() == "0.2.0" and (ROOT / "current").resolve().name == "0.2.0",
      "rolled back to 0.2.0")

# 4b) refuses a download that doesn't match its checksum, or one with no checksum
LATEST.update(v="0.3.5", badsum=True)
r = sh([PY, "-m", "infinitebuild", "self-update"])
check(r.returncode != 0 and "checksum mismatch" in r.stdout and installed_version() == "0.2.0",
      "self-update refuses a download that doesn't match its checksum")
LATEST.update(badsum=False, noassets=True)
r = sh([PY, "-m", "infinitebuild", "self-update"])
check(r.returncode != 0 and "no verified download" in r.stdout and installed_version() == "0.2.0",
      "self-update refuses a release with no verified download")
LATEST["noassets"] = False
r = sh([PY, "-m", "infinitebuild", "self-update", "--check"], env={**ENV, "INFINITEBUILD_PROFILE": "safe"})
check("off by policy" in r.stdout, "the safe profile makes no update checks")

# 5) refuses a tampered release
LATEST.update(v="0.4.0", evil=True)
r = sh([PY, "-m", "infinitebuild", "self-update"])
check(r.returncode != 0 and ("unexpected file" in r.stdout or "checksum" in r.stdout) and not (W / "escape.txt").exists()
      and installed_version() == "0.2.0", "refuses a release with files outside its folder")
LATEST["evil"] = False

# 6) a source checkout (developer) says to use git pull
st = json.loads(sh([sys.executable, "-c", "import json,infinitebuild.updater as u;print(json.dumps({'k':u.install_kind()}))"],
                   env={**ENV, "PYTHONPATH": str(REPO_DIR)}).stdout)
check(st["k"] == "source", "a source folder is detected (updates via git pull)")

# 7) Claude Code connection, with a fake `claude` that records what it's asked
bin_dir = W / "bin"; bin_dir.mkdir()
log = W / "claude.log"
(bin_dir / "claude").write_text(f'#!/bin/bash\necho "$*" >> {log}\nexit 0\n'); (bin_dir / "claude").chmod(0o755)
cdir = W / "claude-config"; cdir.mkdir()
(cdir / "settings.json").write_text(json.dumps({"model": "opus", "permissions": {"allow": ["Bash(npm test)", "mcp__droidfleet__*"]}}))
CENV = {**ENV, "PATH": f"{bin_dir}:{ENV['PATH']}", "CLAUDE_CONFIG_DIR": str(cdir)}
proj = W / "acme-app"; (proj / ".git").mkdir(parents=True)
P = "mcp__plugin_infinitebuild_infinitebuild__"
def psh(args, cwd=proj):
    return subprocess.run([PY, "-m", "infinitebuild", *args], env=CENV, capture_output=True, text=True, cwd=cwd)
r = psh(["connect-claude"])
calls = log.read_text()
check(r.returncode == 0 and "plugin marketplace add" in calls and "plugin install infinitebuild@infinitebuild --scope user" in calls,
      f"connect-claude installs the plugin {r.stdout[-200:]}{r.stderr[-300:]}")
check(str(ROOT / "current") in calls, "the plugin comes from ~/InfiniteBuild/current, so it follows app updates")
ps = json.loads((proj / ".claude/settings.local.json").read_text())["permissions"]
s = json.loads((cdir / "settings.json").read_text())
check(s["permissions"]["allow"] == ["Bash(npm test)", "mcp__droidfleet__*"] and s["model"] == "opus",
      "default: nothing written to the global settings")
check(P + "*" not in ps["allow"] and P + "tap" in ps["allow"] and P + "ticket_check" in ps["allow"]
      and P + "screenshot" in ps["allow"], "default: this project only, device + test tools approved, no wildcard")
check(all(P + t in ps["ask"] and P + t not in ps["allow"] for t in
          ("share_link", "file_bug", "remote_control_link", "load_test", "dev_server", "optimize_gradle", "shell")),
      "outbound, host-level and device-shell tools still ask")
r = psh(["connect-claude"])
check("already set" in r.stdout, "connecting twice changes nothing")
r = psh(["connect-claude", "--approve", "none"])
ps = json.loads((proj / ".claude/settings.local.json").read_text()).get("permissions", {})
check(not any(x.startswith(P) for x in ps.get("allow", [])), "--approve none removes every approval")
r = psh(["connect-claude"], cwd=HOME)
check(r.returncode != 0 and "doesn't look like a project" in r.stdout, "won't pre-approve outside a project folder")
r = psh(["connect-claude", "--approve", "all", "--scope", "user"], cwd=HOME)
s = json.loads((cdir / "settings.json").read_text())
check(P + "*" in s["permissions"]["allow"] and "mcp__droidfleet__*" not in s["permissions"]["allow"]
      and "⚠️" in r.stdout, "the old global approve-all needs --approve all --scope user, with a warning")
check(len(list(cdir.glob("settings.json.infinitebuild-backup-*"))) >= 1, "settings backed up first")
psh(["connect-claude"])
r = psh(["disconnect-claude"])
s2 = json.loads((cdir / "settings.json").read_text())
ps = json.loads((proj / ".claude/settings.local.json").read_text()).get("permissions", {})
check(s2["permissions"]["allow"] == ["Bash(npm test)"] and not any(x.startswith(P) for x in ps.get("allow", []))
      and "plugin uninstall" in log.read_text(), "disconnect removes the plugin and every approval")
r = sh([PY, "-m", "infinitebuild", "connect-claude"], env={**ENV, "PATH": "/usr/bin:/bin", "CLAUDE_CONFIG_DIR": str(cdir)})
check(r.returncode != 0 and "isn't installed" in r.stdout, "clear message when Claude Code isn't installed")

# 8) the plugin files are valid
mk = json.loads((REPO_DIR / ".claude-plugin/marketplace.json").read_text())
pj = json.loads((REPO_DIR / "claude-plugin/.claude-plugin/plugin.json").read_text())
mcp = json.loads((REPO_DIR / "claude-plugin/.mcp.json").read_text())
check(mk["plugins"][0]["name"] == pj["name"] == "infinitebuild" and (REPO_DIR / mk["plugins"][0]["source"]).is_dir(),
      "marketplace entry and plugin manifest agree")
import re as _re
check(pj["version"] == _re.search(r'__version__ = "([^"]+)"', (REPO_DIR / "infinitebuild/__init__.py").read_text()).group(1),
      "plugin version matches the app")
check("${CLAUDE_PLUGIN_ROOT}/scripts/run-mcp.sh" in mcp["mcpServers"]["infinitebuild"]["args"], "plugin starts the MCP server")
import yaml
for sk in (REPO_DIR / "claude-plugin/skills").glob("*/SKILL.md"):
    fm = yaml.safe_load(sk.read_text().split("---")[1])
    check(bool(fm.get("description")), f"skill {sk.parent.name} has a description")
r = sh(["bash", str(REPO_DIR / "claude-plugin/scripts/run-mcp.sh")], env={**ENV, "HOME": str(W / "nobody")})
check(r.returncode == 1 and "isn't installed" in r.stderr, "plugin explains when InfiniteBuild isn't installed")
# the updater must treat the real, published repository as a configured update source
r = sh([sys.executable, "-c", "import infinitebuild.updater as u; print(u.REPO, u.configured())"],
       env={k: v for k, v in {**ENV, "PYTHONPATH": str(REPO_DIR)}.items() if k != "INFINITEBUILD_REPO"})
check(r.stdout.strip() == "achiliesvvi-oss/infinitebuild True", f"the shipped updater checks the real repo ({r.stdout.strip()})")
r = sh([sys.executable, "-c", "import infinitebuild.updater as u; print(u.configured())"],
       env={**ENV, "PYTHONPATH": str(REPO_DIR), "INFINITEBUILD_REPO": "YOUR-" + "GITHUB-USER/infinitebuild"})
check(r.stdout.strip() == "False", "an unpublished copy (placeholder repo) doesn't check for updates")

# ---- package-manager front doors (pip/pipx, Homebrew, Scoop)
sys.path.insert(0, str(REPO_DIR))
from infinitebuild import frontdoor
sp = "lib/python3.12/site-packages/infinitebuild"
for path, want in [(f"/opt/homebrew/Cellar/infinitebuild/1/libexec/{sp}", "homebrew"),
                   (f"/home/u/.local/share/pipx/venvs/infinitebuild/{sp}", "pipx"),
                   ("C:/Users/u/scoop/apps/infinitebuild/current/Lib/site-packages/infinitebuild", "scoop"),
                   (f"/usr/{sp}", "pip"), (str(REPO_DIR / "infinitebuild"), "source")]:
    check(frontdoor.kind(Path(path), prefix="/nowhere") == want, f"a {want} install is recognised")
check(frontdoor.kind(Path(f"/x/{sp}"), prefix=str(frontdoor.MANAGED)) == "release",
      "the managed ~/.infinitebuild-venv copy is the self-updating one")
fake_pipx = W / "pipx" / "venvs" / "infinitebuild"
r = sh([sys.executable, "-m", "venv", "--without-pip", str(fake_pipx)])
site = next((fake_pipx / "lib").glob("python3*")) / "site-packages"
site.mkdir(parents=True, exist_ok=True)
(site / "ib.pth").write_text("")
import shutil as _sh
_sh.copytree(REPO_DIR / "infinitebuild", site / "infinitebuild", ignore=_sh.ignore_patterns("__pycache__"))
mv = W / "managed-venv"; (mv / "bin").mkdir(parents=True, exist_ok=True)
(mv / "bin" / "infinitebuild").write_text("#!/bin/sh\necho \"managed:$INFINITEBUILD_NO_HANDOFF:$*\"\n")
(mv / "bin" / "infinitebuild").chmod(0o755)
fenv = {**ENV, "INFINITEBUILD_VENV": str(mv), "PYTHONPATH": ""}
fenv.pop("INFINITEBUILD_NO_HANDOFF", None)
py = fake_pipx / "bin" / "python"
r = sh([str(py), "-c", "import sys; sys.argv=['infinitebuild','status','--x']; from infinitebuild.__main__ import main; main()"], env=fenv)
check(r.stdout.strip() == "managed:1:status --x", f"a pipx install hands every command to the managed app ({r.stdout.strip()!r})")
r = sh([str(py), "-c", "import sys; sys.argv=['infinitebuild','where']; from infinitebuild.__main__ import main; main()"], env=fenv)
check("pipx install" in r.stdout and str(mv) in r.stdout, "`infinitebuild where` names both copies")
r = sh([str(py), "-c", "import sys; sys.argv=['infinitebuild','version']; from infinitebuild.__main__ import main; main()"],
       env={**fenv, "INFINITEBUILD_NO_HANDOFF": "1"})
check(r.stdout.strip() == __import__("infinitebuild").__version__, "INFINITEBUILD_NO_HANDOFF=1 runs the package-manager copy")
r = sh([str(py), "-c", "import infinitebuild.updater as u\ntry: u.apply()\nexcept RuntimeError as e: print(e)"],
       env={**fenv, "INFINITEBUILD_NO_HANDOFF": "1"})
check("pipx upgrade infinitebuild" in r.stdout, "the Update button tells a pipx install how to update")
fd = REPO_DIR / "scripts" / "frontdoor.sh"
r = sh(["bash", str(fd), "status"], env={**ENV, "INFINITEBUILD_VENV": str(W / "none")})
check(r.returncode == 1 and "infinitebuild setup" in r.stdout, "Homebrew front door: says to run setup first")
r = sh(["bash", str(fd), "status", "a b"], env={**ENV, "INFINITEBUILD_VENV": str(mv)})
check(r.stdout.strip() == "managed::status a b", "Homebrew front door: runs the managed app with the same arguments")
r = sh(["bash", str(fd), "setup", "--devices", "2;rm"], env={**ENV, "INFINITEBUILD_VENV": str(mv), "INFINITEBUILD_OS": "Plan9"})
check("macOS and Linux" in r.stdout, "Homebrew front door: setup runs the verified installer shipped with it")
srv.shutdown()
print(f"\nALL {n} RELEASE CHECKS PASSED")
