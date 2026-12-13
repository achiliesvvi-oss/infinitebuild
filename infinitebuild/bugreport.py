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
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("result.json", json.dumps(result, indent=2))
        z.writestr("failed_api_calls.json", json.dumps(flows, indent=2))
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
    return zpath, "\n".join(md)


def file_github_issue(title: str, body: str, repo: str | None = None, labels: str = "bug,infinitebuild") -> str:
    if not shutil.which("gh"):
        raise RuntimeError("GitHub CLI (gh) is not installed / logged in")
    cmd = ["gh", "issue", "create", "--title", title, "--body", body, "--label", labels]
    if repo:
        cmd += ["--repo", repo]
    return subprocess.check_output(cmd, text=True).strip()
