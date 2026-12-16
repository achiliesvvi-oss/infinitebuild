"""Turn a failed device result into a bug bundle (zip) and optionally a GitHub issue."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

from . import network


def bundle(summary: dict, result: dict, out_dir: str | Path) -> tuple[Path, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    name = f"bug-{result['serial'].replace(':', '_')}"
    zpath = out / f"{name}.zip"
    flows = [f for f in network.read_flows(device=result["serial"]) if f["id"] in
             {e.rsplit("(id ", 1)[-1].rstrip(")") for e in result.get("api_errors", [])}]
    from .dlp import redact
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:  # bug bundles get shared: secrets out
        z.writestr("result.json", redact(json.dumps(result, indent=2)))
        z.writestr("failed_api_calls.json", redact(json.dumps(flows, indent=2)))
        for s in result.get("screenshots", []):
            if os.path.exists(s):
                z.write(s, f"screens/{Path(s).name}")
        for v in Path(summary["run_dir"]).glob(f"{result['serial'].replace(':', '_')}/*.mp4"):
            z.write(v, f"video/{v.name}")
    base = os.environ.get("INFINITEBUILD_PUBLIC_URL", "").rstrip("/")
    def link(p):
        return f"{base}/files/{p}" if base else p
    md = [f"### {summary['test']} failed on `{result['serial']}`", "",
          f"**Step {result.get('failed_step')}:** `{result.get('step')}`", "",
          f"**Error:** {result.get('error')}", ""]
    if result.get("crashes"):
        md += ["**Crash:**", "```", result["crashes"][-1][:3000], "```", ""]
    if result.get("api_errors"):
        md += ["**Failed API calls:**"] + [f"- `{e}`" for e in result["api_errors"][:15]] + [""]
    if result.get("visual"):
        md += ["**Visual checks:**"] + [f"- {v}" for v in result["visual"]] + [""]
    md += ["**Screenshots:**"] + [f"- {link(s)}" for s in result.get("screenshots", [])]
    md += ["", f"Bug bundle: {link(str(zpath))}"]
    return zpath, redact("\n".join(md))


def file_github_issue(title: str, body: str, repo: str | None = None, labels: str = "bug,infinitebuild") -> str:
    from .dlp import redact
    title, body = redact(title), redact(body)
    if not shutil.which("gh"):
        raise RuntimeError("GitHub CLI (gh) is not installed / logged in")
    cmd = ["gh", "issue", "create", "--title", title, "--body", body, "--label", labels]
    if repo:
        cmd += ["--repo", repo]
    return subprocess.check_output(cmd, text=True).strip()


def file_linear_issue(title: str, body: str, team: str | None = None) -> str:
    """Create a Linear issue. Needs LINEAR_API_KEY (Linear > Settings > API) and a team key
    (e.g. "ENG"), passed in or saved with: infinitebuild config bugs.linear_team ENG"""
    import urllib.request
    from .dlp import redact
    title, body = redact(title), redact(body)
    key = os.environ.get("LINEAR_API_KEY") or _config().get("bugs.linear_api_key")
    team = team or _config().get("bugs.linear_team")
    if not key or not team:
        raise RuntimeError("set LINEAR_API_KEY and a team key (infinitebuild config bugs.linear_team ENG)")
    api = os.environ.get("INFINITEBUILD_LINEAR_API", "https://api.linear.app/graphql")
    from urllib.parse import urlparse
    _u = urlparse(api)
    if not (_u.scheme == "https" or (_u.scheme == "http" and _u.hostname in ("127.0.0.1", "localhost", "::1"))):
        raise RuntimeError("INFINITEBUILD_LINEAR_API must be an https:// URL (the request carries your API key)")

    def gql(query: str, variables: dict) -> dict:
        req = urllib.request.Request(api, data=json.dumps({"query": query, "variables": variables}).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": key})
        with urllib.request.urlopen(req, timeout=20) as r:  # nosec B310 - https enforced above
            out = json.loads(r.read())
        if out.get("errors"):
            raise RuntimeError(out["errors"][0].get("message", "Linear error"))
        return out["data"]

    teams = gql("query($k:String!){teams(filter:{key:{eq:$k}}){nodes{id}}}", {"k": team})["teams"]["nodes"]
    if not teams:
        raise RuntimeError(f"no Linear team with key {team}")
    issue = gql("mutation($i:IssueCreateInput!){issueCreate(input:$i){success issue{url identifier}}}",
                {"i": {"teamId": teams[0]["id"], "title": title, "description": body}})["issueCreate"]["issue"]
    return issue["url"]


def _config() -> dict:
    from .images import load_config
    return load_config()
